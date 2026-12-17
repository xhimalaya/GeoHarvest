"""SQLite-backed Observatory store, Zarr v3 coverage prober, and accuracy verification."""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from geoharvest_ai.data.cube import (
    ANOMALY_VAR_MAP,
    CORE_VARIABLES,
    compute_standardized_anomalies,
    open_cube_zarr_v3,
)
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import (
    AccuracySummary,
    DataSourceConfig,
    DataSourceCoverageStatus,
    DataSourceCreate,
    DataSourceUpdate,
    DownloadVersionSummary,
    FreshnessStatus,
    PredictionCreate,
    PredictionRecord,
    QueryAuditCreate,
    QueryAuditRecord,
    RetrainRunRecord,
    RetrainScheduleConfig,
    RetrainScheduleCreate,
    RetrainScheduleUpdate,
)

_TARGET_ALIAS_TO_PHYSICAL: dict[str, str] = {
    "snow_cover_anomaly": "snow_cover_pct",
    "lst_anomaly": "lst_c",
}


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _iso_dt(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    return datetime.fromisoformat(raw)


def _iso_date(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    return date.fromisoformat(raw)


class ObservatoryStore:
    """Headless SQLite store for data sources, schedules, retrain runs, accuracy, and queries."""

    def __init__(
        self,
        db_path: Path | str = "artifacts/ops/observatory.db",
        *,
        seed_path: Path | str | None = "configs/data_sources.yaml",
        ontology_path: Path | str | None = "configs/physical_ontology.yaml",
    ) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._seed_path = Path(seed_path) if seed_path is not None else None
        self._ontology_vars: frozenset[str] = self._load_ontology_variables(ontology_path)
        self._init_db()
        if self._seed_path is not None and self._seed_path.is_file():
            self._seed_default_sources_if_empty(self._seed_path)

    @property
    def db_path(self) -> Path:
        """Return the SQLite database path."""
        return self._db_path

    @staticmethod
    def _load_ontology_variables(ontology_path: Path | str | None) -> frozenset[str]:
        if ontology_path is None:
            return frozenset(CORE_VARIABLES)
        path = Path(ontology_path)
        if not path.is_file():
            return frozenset(CORE_VARIABLES)
        kg = PhysicalKnowledgeGraph.from_yaml(path)
        return frozenset(kg.node_names)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS data_sources (
                    source_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    variables_json TEXT NOT NULL,
                    band_mapping_json TEXT NOT NULL,
                    spatial_resolution TEXT NOT NULL,
                    temporal_cadence TEXT NOT NULL,
                    archive_start_date TEXT NOT NULL,
                    archive_end_date TEXT,
                    latency_days INTEGER NOT NULL DEFAULT 0,
                    aoi_default TEXT NOT NULL DEFAULT 'Indus_Ladakh',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    requires_spatial_aggregation INTEGER NOT NULL DEFAULT 0,
                    extra_params_json TEXT NOT NULL DEFAULT '{}',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS retrain_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    interval_type TEXT NOT NULL,
                    interval_value TEXT NOT NULL,
                    target_variables_json TEXT NOT NULL,
                    lead_months_json TEXT NOT NULL,
                    sync_sources_before_retrain INTEGER NOT NULL DEFAULT 1,
                    auto_promote_on_improvement INTEGER NOT NULL DEFAULT 1,
                    max_rmse_regression_pct REAL NOT NULL DEFAULT 0.0,
                    next_run_at TEXT,
                    last_run_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS retrain_runs (
                    run_id TEXT PRIMARY KEY,
                    schedule_id TEXT,
                    trigger TEXT NOT NULL,
                    status TEXT NOT NULL,
                    data_cutoff_date TEXT NOT NULL,
                    dataset_versions_used_json TEXT NOT NULL DEFAULT '{}',
                    champion_metrics_json TEXT NOT NULL DEFAULT '{}',
                    candidate_metrics_json TEXT NOT NULL DEFAULT '{}',
                    promotion_decision TEXT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error_message TEXT
                );

                CREATE TABLE IF NOT EXISTS prediction_records (
                    prediction_id TEXT PRIMARY KEY,
                    query_id TEXT,
                    model_version TEXT NOT NULL,
                    issuance_date TEXT NOT NULL,
                    target_date TEXT NOT NULL,
                    lead_months INTEGER NOT NULL,
                    unit_id TEXT NOT NULL,
                    subregion TEXT NOT NULL,
                    target_variable TEXT NOT NULL,
                    combined_pred REAL NOT NULL,
                    lower_bound REAL NOT NULL,
                    upper_bound REAL NOT NULL,
                    expert_weights_json TEXT NOT NULL DEFAULT '{}',
                    expert_predictions_json TEXT NOT NULL DEFAULT '{}',
                    realized_value REAL,
                    abs_error REAL,
                    covered_by_interval INTEGER,
                    verification_status TEXT NOT NULL DEFAULT 'pending'
                );

                CREATE TABLE IF NOT EXISTS query_audit_logs (
                    query_id TEXT PRIMARY KEY,
                    asked_at TEXT NOT NULL,
                    question_text TEXT NOT NULL,
                    parsed_intent_json TEXT NOT NULL DEFAULT '{}',
                    data_sources_used_json TEXT NOT NULL DEFAULT '[]',
                    model_version TEXT NOT NULL,
                    activated_experts_json TEXT NOT NULL DEFAULT '[]',
                    expert_weights_json TEXT NOT NULL DEFAULT '{}',
                    summary_answer TEXT NOT NULL,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    prediction_ids_json TEXT NOT NULL DEFAULT '[]',
                    verification_summary_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )

    def _seed_default_sources_if_empty(self, seed_path: Path) -> None:
        with self._connect() as conn:
            count = int(conn.execute("SELECT COUNT(*) FROM data_sources").fetchone()[0])
            if count > 0:
                return
        raw = yaml.safe_load(seed_path.read_text(encoding="utf-8")) or {}
        for item in raw.get("sources", []):
            payload = DataSourceCreate.model_validate(item)
            self.create_source(payload)

    # ------------------------------------------------------------------
    # Data Sources CRUD
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_source(row: sqlite3.Row) -> DataSourceConfig:
        return DataSourceConfig(
            source_id=str(row["source_id"]),
            name=str(row["name"]),
            provider=row["provider"],
            asset_id=str(row["asset_id"]),
            variables=json.loads(row["variables_json"]),
            band_mapping=json.loads(row["band_mapping_json"]),
            spatial_resolution=str(row["spatial_resolution"]),
            temporal_cadence=str(row["temporal_cadence"]),
            archive_start_date=date.fromisoformat(str(row["archive_start_date"])),
            archive_end_date=_parse_date(row["archive_end_date"]),
            latency_days=int(row["latency_days"]),
            aoi_default=str(row["aoi_default"]),
            enabled=bool(row["enabled"]),
            requires_spatial_aggregation=bool(row["requires_spatial_aggregation"]),
            extra_params=json.loads(row["extra_params_json"]),
            archived=bool(row["archived"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
        )

    def list_sources(
        self,
        *,
        include_disabled: bool = True,
        include_archived: bool = False,
    ) -> list[DataSourceConfig]:
        """Return configured Observatory data sources."""
        clauses: list[str] = []
        if not include_archived:
            clauses.append("archived = 0")
        if not include_disabled:
            clauses.append("enabled = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM data_sources {where} ORDER BY created_at ASC, source_id ASC"
            ).fetchall()
        return [self._row_to_source(r) for r in rows]

    def get_source(self, source_id: str) -> DataSourceConfig:
        """Fetch a single data source by ``source_id`` or raise ``KeyError``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM data_sources WHERE source_id = ?", (source_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown data source: {source_id!r}")
        return self._row_to_source(row)

    def create_source(self, payload: DataSourceCreate) -> DataSourceConfig:
        """Create and persist a new Observatory data source."""
        now = _utc_now()
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO data_sources (
                        source_id, name, provider, asset_id, variables_json, band_mapping_json,
                        spatial_resolution, temporal_cadence, archive_start_date, archive_end_date,
                        latency_days, aoi_default, enabled, requires_spatial_aggregation,
                        extra_params_json, archived, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        payload.source_id,
                        payload.name,
                        payload.provider,
                        payload.asset_id,
                        json.dumps(payload.variables),
                        json.dumps(payload.band_mapping),
                        payload.spatial_resolution,
                        payload.temporal_cadence,
                        payload.archive_start_date.isoformat(),
                        _iso_date(payload.archive_end_date),
                        payload.latency_days,
                        payload.aoi_default,
                        int(payload.enabled),
                        int(payload.requires_spatial_aggregation),
                        json.dumps(payload.extra_params),
                        now.isoformat(),
                        now.isoformat(),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Data source {payload.source_id!r} already exists") from exc
        return self.get_source(payload.source_id)

    def update_source(self, source_id: str, payload: DataSourceUpdate) -> DataSourceConfig:
        """Modify an existing Observatory data source with full schema re-validation."""
        existing = self.get_source(source_id)
        merged = existing.model_dump()
        updates = payload.model_dump(exclude_unset=True)
        clear_end = bool(updates.pop("clear_archive_end_date", False))
        for key, value in updates.items():
            if value is not None or key == "archive_end_date":
                merged[key] = value
        if clear_end:
            merged["archive_end_date"] = None

        now = _utc_now()
        merged["updated_at"] = now
        validated = DataSourceConfig.model_validate(merged)

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE data_sources SET
                    name = ?, provider = ?, asset_id = ?, variables_json = ?,
                    band_mapping_json = ?, spatial_resolution = ?, temporal_cadence = ?,
                    archive_start_date = ?, archive_end_date = ?, latency_days = ?,
                    aoi_default = ?, enabled = ?, requires_spatial_aggregation = ?,
                    extra_params_json = ?, updated_at = ?
                WHERE source_id = ?
                """,
                (
                    validated.name,
                    validated.provider,
                    validated.asset_id,
                    json.dumps(validated.variables),
                    json.dumps(validated.band_mapping),
                    validated.spatial_resolution,
                    validated.temporal_cadence,
                    validated.archive_start_date.isoformat(),
                    _iso_date(validated.archive_end_date),
                    validated.latency_days,
                    validated.aoi_default,
                    int(validated.enabled),
                    int(validated.requires_spatial_aggregation),
                    json.dumps(validated.extra_params),
                    now.isoformat(),
                    source_id,
                ),
            )
        return self.get_source(source_id)

    def _source_is_referenced_in_audit(self, source_id: str) -> bool:
        with self._connect() as conn:
            runs = conn.execute("SELECT dataset_versions_used_json FROM retrain_runs").fetchall()
            for row in runs:
                versions = json.loads(row["dataset_versions_used_json"])
                if source_id in versions:
                    return True
            queries = conn.execute("SELECT data_sources_used_json FROM query_audit_logs").fetchall()
            for row in queries:
                used = json.loads(row["data_sources_used_json"])
                if any(
                    isinstance(item, dict) and item.get("source_id") == source_id for item in used
                ):
                    return True
        return False

    def delete_source(self, source_id: str) -> dict[str, str]:
        """Archive source if referenced in historical runs/queries, else hard-delete cleanly."""
        self.get_source(source_id)
        if self._source_is_referenced_in_audit(source_id):
            now = _utc_now()
            with self._connect() as conn:
                conn.execute(
                    "UPDATE data_sources SET enabled = 0, archived = 1, updated_at = ? "
                    "WHERE source_id = ?",
                    (now.isoformat(), source_id),
                )
            return {"source_id": source_id, "action": "archived"}

        with self._connect() as conn:
            conn.execute("DELETE FROM data_sources WHERE source_id = ?", (source_id,))
        return {"source_id": source_id, "action": "deleted"}

    # ------------------------------------------------------------------
    # Zarr v3 Cube Coverage Prober
    # ------------------------------------------------------------------

    def probe_cube_coverage(self, cube_path: Path | str) -> dict[str, dict[str, Any]]:
        """Probe a Phase 1 Zarr v3 cube for per-variable temporal range and missingness."""
        path = Path(cube_path)
        if not path.exists():
            return {}

        try:
            ds = open_cube_zarr_v3(path)
        except ImportError:
            return {}
        try:
            times = pd.DatetimeIndex(ds.coords["time"].values)
            n_time = len(times)
            n_units = int(ds.sizes["unit_id"])
            coverage: dict[str, dict[str, Any]] = {}
            for var_name in ds.data_vars:
                arr = ds[var_name].to_numpy().astype(np.float64)
                finite_mask = np.isfinite(arr)
                total = arr.size
                missing_frac = float(1.0 - (np.sum(finite_mask) / total)) if total > 0 else 1.0
                valid_time_idx = np.where(np.any(finite_mask, axis=1))[0]
                if len(valid_time_idx) > 0:
                    local_start: date | None = times[int(valid_time_idx[0])].date()
                    local_end: date | None = times[int(valid_time_idx[-1])].date()
                else:
                    local_start = None
                    local_end = None
                coverage[str(var_name)] = {
                    "local_start_date": local_start,
                    "local_end_date": local_end,
                    "missing_fraction": round(missing_frac, 6),
                    "n_timestamps": n_time,
                    "n_units": n_units,
                }
            return coverage
        finally:
            ds.close()

    def list_sources_with_coverage(
        self,
        *,
        cube_path: Path | str | None = None,
        downloads: Sequence[DownloadVersionSummary] = (),
        include_disabled: bool = True,
        reference_date: date | None = None,
    ) -> list[DataSourceCoverageStatus]:
        """Merge configured sources with live Zarr v3 cube coverage and native download jobs."""
        sources = self.list_sources(include_disabled=include_disabled)
        probed = self.probe_cube_coverage(cube_path) if cube_path is not None else {}
        ref_dt = reference_date or date.today()

        dl_by_source: dict[str, list[DownloadVersionSummary]] = {}
        for item in downloads:
            dl_by_source.setdefault(item.source_id, []).append(item)

        enriched: list[DataSourceCoverageStatus] = []
        for src in sources:
            onto_vars = [v for v in src.variables if v in self._ontology_vars]
            aux_vars = [v for v in src.variables if v not in self._ontology_vars]

            matched_cov = [probed[v] for v in src.variables if v in probed]
            starts = [c["local_start_date"] for c in matched_cov if c["local_start_date"]]
            ends = [c["local_end_date"] for c in matched_cov if c["local_end_date"]]
            local_start = min(starts) if starts else None
            local_end = max(ends) if ends else None
            missing_frac = (
                round(float(np.mean([c["missing_fraction"] for c in matched_cov])), 6)
                if matched_cov
                else None
            )
            latest_qc_score = (
                round(max(0.0, min(1.0, 1.0 - 0.5 * missing_frac)), 4)
                if missing_frac is not None
                else None
            )

            src_downloads = dl_by_source.get(src.source_id, [])
            active_jobs = [d for d in src_downloads if d.status in ("queued", "downloading")]
            completed_versions = [d for d in src_downloads if d.status == "downloaded"]

            freshness: FreshnessStatus
            if active_jobs:
                freshness = "downloading"
            elif local_end is None and not completed_versions:
                freshness = "missing"
            elif local_end is not None:
                stale_cutoff = ref_dt - timedelta(days=max(45, src.latency_days + 45))
                freshness = "fresh" if local_end >= stale_cutoff else "stale"
            else:
                freshness = "fresh"

            enriched.append(
                DataSourceCoverageStatus(
                    **src.model_dump(),
                    local_start_date=local_start,
                    local_end_date=local_end,
                    missing_fraction=missing_frac,
                    latest_qc_score=latest_qc_score,
                    freshness_status=freshness,
                    ontology_mapped_variables=onto_vars,
                    auxiliary_variables=aux_vars,
                    active_download_jobs=active_jobs,
                    downloaded_versions=completed_versions,
                )
            )
        return enriched

    # ------------------------------------------------------------------
    # Retraining Schedules & Runs
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_schedule(row: sqlite3.Row) -> RetrainScheduleConfig:
        return RetrainScheduleConfig(
            schedule_id=str(row["schedule_id"]),
            name=str(row["name"]),
            enabled=bool(row["enabled"]),
            interval_type=row["interval_type"],
            interval_value=str(row["interval_value"]),
            target_variables=json.loads(row["target_variables_json"]),
            lead_months=json.loads(row["lead_months_json"]),
            sync_sources_before_retrain=bool(row["sync_sources_before_retrain"]),
            auto_promote_on_improvement=bool(row["auto_promote_on_improvement"]),
            max_rmse_regression_pct=float(row["max_rmse_regression_pct"]),
            next_run_at=_parse_dt(row["next_run_at"]),
            last_run_at=_parse_dt(row["last_run_at"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
        )

    def list_schedules(self) -> list[RetrainScheduleConfig]:
        """Return all configured retraining schedules."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM retrain_schedules ORDER BY created_at ASC, schedule_id ASC"
            ).fetchall()
        return [self._row_to_schedule(r) for r in rows]

    def get_schedule(self, schedule_id: str) -> RetrainScheduleConfig:
        """Fetch a retraining schedule by ID or raise ``KeyError``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM retrain_schedules WHERE schedule_id = ?", (schedule_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown retrain schedule: {schedule_id!r}")
        return self._row_to_schedule(row)

    def create_schedule(
        self, payload: RetrainScheduleCreate, *, next_run_at: datetime | None = None
    ) -> RetrainScheduleConfig:
        """Create and persist a recurring retraining schedule."""
        sched_id = payload.schedule_id or f"sched_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO retrain_schedules (
                        schedule_id, name, enabled, interval_type, interval_value,
                        target_variables_json, lead_months_json,
                        sync_sources_before_retrain, auto_promote_on_improvement,
                        max_rmse_regression_pct, next_run_at, last_run_at,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        sched_id,
                        payload.name,
                        int(payload.enabled),
                        payload.interval_type,
                        payload.interval_value,
                        json.dumps(payload.target_variables),
                        json.dumps(payload.lead_months),
                        int(payload.sync_sources_before_retrain),
                        int(payload.auto_promote_on_improvement),
                        payload.max_rmse_regression_pct,
                        _iso_dt(next_run_at),
                        now.isoformat(),
                        now.isoformat(),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Retrain schedule {sched_id!r} already exists") from exc
        return self.get_schedule(sched_id)

    def update_schedule(
        self,
        schedule_id: str,
        payload: RetrainScheduleUpdate,
        *,
        next_run_at: datetime | None = None,
        last_run_at: datetime | None = None,
    ) -> RetrainScheduleConfig:
        """Update an existing retraining schedule."""
        existing = self.get_schedule(schedule_id)
        merged = existing.model_dump()
        for key, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                merged[key] = value
        if next_run_at is not None:
            merged["next_run_at"] = next_run_at
        if last_run_at is not None:
            merged["last_run_at"] = last_run_at
        now = _utc_now()
        merged["updated_at"] = now
        validated = RetrainScheduleConfig.model_validate(merged)

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE retrain_schedules SET
                    name = ?, enabled = ?, interval_type = ?, interval_value = ?,
                    target_variables_json = ?, lead_months_json = ?,
                    sync_sources_before_retrain = ?, auto_promote_on_improvement = ?,
                    max_rmse_regression_pct = ?, next_run_at = ?, last_run_at = ?,
                    updated_at = ?
                WHERE schedule_id = ?
                """,
                (
                    validated.name,
                    int(validated.enabled),
                    validated.interval_type,
                    validated.interval_value,
                    json.dumps(validated.target_variables),
                    json.dumps(validated.lead_months),
                    int(validated.sync_sources_before_retrain),
                    int(validated.auto_promote_on_improvement),
                    validated.max_rmse_regression_pct,
                    _iso_dt(validated.next_run_at),
                    _iso_dt(validated.last_run_at),
                    now.isoformat(),
                    schedule_id,
                ),
            )
        return self.get_schedule(schedule_id)

    def delete_schedule(self, schedule_id: str) -> None:
        """Delete a retraining schedule by ID."""
        self.get_schedule(schedule_id)
        with self._connect() as conn:
            conn.execute("DELETE FROM retrain_schedules WHERE schedule_id = ?", (schedule_id,))

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> RetrainRunRecord:
        return RetrainRunRecord(
            run_id=str(row["run_id"]),
            schedule_id=row["schedule_id"],
            trigger=row["trigger"],
            status=row["status"],
            data_cutoff_date=date.fromisoformat(str(row["data_cutoff_date"])),
            dataset_versions_used=json.loads(row["dataset_versions_used_json"]),
            champion_metrics=json.loads(row["champion_metrics_json"]),
            candidate_metrics=json.loads(row["candidate_metrics_json"]),
            promotion_decision=row["promotion_decision"],
            started_at=datetime.fromisoformat(str(row["started_at"])),
            finished_at=_parse_dt(row["finished_at"]),
            error_message=row["error_message"],
        )

    def save_retrain_run(self, record: RetrainRunRecord) -> RetrainRunRecord:
        """Insert or update a retraining run audit record."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO retrain_runs (
                    run_id, schedule_id, trigger, status, data_cutoff_date,
                    dataset_versions_used_json, champion_metrics_json, candidate_metrics_json,
                    promotion_decision, started_at, finished_at, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    dataset_versions_used_json = excluded.dataset_versions_used_json,
                    champion_metrics_json = excluded.champion_metrics_json,
                    candidate_metrics_json = excluded.candidate_metrics_json,
                    promotion_decision = excluded.promotion_decision,
                    finished_at = excluded.finished_at,
                    error_message = excluded.error_message
                """,
                (
                    record.run_id,
                    record.schedule_id,
                    record.trigger,
                    record.status,
                    record.data_cutoff_date.isoformat(),
                    json.dumps(record.dataset_versions_used),
                    json.dumps(record.champion_metrics),
                    json.dumps(record.candidate_metrics),
                    record.promotion_decision,
                    record.started_at.isoformat(),
                    _iso_dt(record.finished_at),
                    record.error_message,
                ),
            )
        return record

    def list_retrain_runs(self, *, limit: int = 50) -> list[RetrainRunRecord]:
        """Return retraining runs ordered newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM retrain_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_run(r) for r in rows]

    # ------------------------------------------------------------------
    # Predictions & Accuracy Verification
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_prediction(row: sqlite3.Row) -> PredictionRecord:
        covered_raw = row["covered_by_interval"]
        return PredictionRecord(
            prediction_id=str(row["prediction_id"]),
            query_id=row["query_id"],
            model_version=str(row["model_version"]),
            issuance_date=date.fromisoformat(str(row["issuance_date"])),
            target_date=date.fromisoformat(str(row["target_date"])),
            lead_months=int(row["lead_months"]),
            unit_id=str(row["unit_id"]),
            subregion=str(row["subregion"]),
            target_variable=str(row["target_variable"]),
            combined_pred=float(row["combined_pred"]),
            lower_bound=float(row["lower_bound"]),
            upper_bound=float(row["upper_bound"]),
            expert_weights=json.loads(row["expert_weights_json"]),
            expert_predictions=json.loads(row["expert_predictions_json"]),
            realized_value=float(row["realized_value"])
            if row["realized_value"] is not None
            else None,
            abs_error=float(row["abs_error"]) if row["abs_error"] is not None else None,
            covered_by_interval=bool(covered_raw) if covered_raw is not None else None,
            verification_status=row["verification_status"],
        )

    def record_prediction(self, payload: PredictionCreate) -> PredictionRecord:
        """Persist a new pending forecast prediction record."""
        pred_id = payload.prediction_id or f"pred_{uuid.uuid4().hex[:12]}"
        record = PredictionRecord(
            prediction_id=pred_id,
            query_id=payload.query_id,
            model_version=payload.model_version,
            issuance_date=payload.issuance_date,
            target_date=payload.target_date,
            lead_months=payload.lead_months,
            unit_id=payload.unit_id,
            subregion=payload.subregion,
            target_variable=payload.target_variable,
            combined_pred=payload.combined_pred,
            lower_bound=payload.lower_bound,
            upper_bound=payload.upper_bound,
            expert_weights=payload.expert_weights,
            expert_predictions=payload.expert_predictions,
            verification_status="pending",
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prediction_records (
                    prediction_id, query_id, model_version, issuance_date, target_date,
                    lead_months, unit_id, subregion, target_variable, combined_pred,
                    lower_bound, upper_bound, expert_weights_json, expert_predictions_json,
                    realized_value, abs_error, covered_by_interval, verification_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 'pending')
                """,
                (
                    record.prediction_id,
                    record.query_id,
                    record.model_version,
                    record.issuance_date.isoformat(),
                    record.target_date.isoformat(),
                    record.lead_months,
                    record.unit_id,
                    record.subregion,
                    record.target_variable,
                    record.combined_pred,
                    record.lower_bound,
                    record.upper_bound,
                    json.dumps(record.expert_weights),
                    json.dumps(record.expert_predictions),
                ),
            )
        return record

    def list_predictions(
        self,
        *,
        subregion: str | None = None,
        target_variable: str | None = None,
        lead_months: int | None = None,
        verification_status: str | None = None,
    ) -> list[PredictionRecord]:
        """List stored predictions with optional filters."""
        clauses: list[str] = []
        params: list[Any] = []
        if subregion:
            clauses.append("subregion = ?")
            params.append(subregion)
        if target_variable:
            clauses.append("target_variable = ?")
            params.append(target_variable)
        if lead_months is not None:
            clauses.append("lead_months = ?")
            params.append(lead_months)
        if verification_status:
            clauses.append("verification_status = ?")
            params.append(verification_status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM prediction_records {where} "
                "ORDER BY target_date DESC, issuance_date DESC, prediction_id ASC",
                params,
            ).fetchall()
        return [self._row_to_prediction(r) for r in rows]

    def verify_pending_predictions(self, cube_path: Path | str) -> dict[str, int]:
        """Verify pending predictions strictly once ``target_date`` exists in the Zarr v3 cube.

        Standardized realized anomalies are computed using climatology fit strictly on
        ``time <= issuance_date`` to match issuance-time forecast calibration.
        """
        pending = self.list_predictions(verification_status="pending")
        if not pending:
            return {"checked": 0, "verified": 0, "still_pending": 0}

        path = Path(cube_path)
        if not path.exists():
            return {"checked": len(pending), "verified": 0, "still_pending": len(pending)}

        ds = open_cube_zarr_v3(path).load()
        times = pd.DatetimeIndex(ds.coords["time"].values)
        available_dates = {ts.date(): ts for ts in times}
        available_units = {str(u) for u in ds.coords["unit_id"].values}

        # Cache standardized anomalies per (issuance_date, physical_var) to avoid redundant work
        anom_cache: dict[tuple[date, str], Any] = {}
        verified_count = 0
        touched_queries: set[str] = set()

        with self._connect() as conn:
            for pred in pending:
                if pred.target_date not in available_dates or pred.unit_id not in available_units:
                    continue
                phys_var = _TARGET_ALIAS_TO_PHYSICAL.get(pred.target_variable, pred.target_variable)
                if phys_var not in ds.data_vars:
                    continue

                cache_key = (pred.issuance_date, phys_var)
                if cache_key not in anom_cache:
                    anom_ds = compute_standardized_anomalies(
                        ds, fit_end_date=pred.issuance_date, variables=(phys_var,)
                    )
                    anom_name = ANOMALY_VAR_MAP.get(phys_var, f"{phys_var}_anomaly")
                    anom_cache[cache_key] = anom_ds[anom_name]

                realized = float(
                    anom_cache[cache_key]
                    .sel(time=available_dates[pred.target_date], unit_id=pred.unit_id)
                    .item()
                )
                if not math.isfinite(realized):
                    continue

                abs_err = abs(realized - pred.combined_pred)
                covered = pred.lower_bound <= realized <= pred.upper_bound
                conn.execute(
                    """
                    UPDATE prediction_records
                    SET realized_value = ?, abs_error = ?, covered_by_interval = ?,
                        verification_status = 'verified'
                    WHERE prediction_id = ?
                    """,
                    (round(realized, 6), round(abs_err, 6), int(covered), pred.prediction_id),
                )
                verified_count += 1
                if pred.query_id:
                    touched_queries.add(pred.query_id)

        for qid in touched_queries:
            self._refresh_query_verification_summary(qid)

        return {
            "checked": len(pending),
            "verified": verified_count,
            "still_pending": len(pending) - verified_count,
        }

    def get_accuracy_summary(
        self,
        *,
        subregion: str | None = None,
        target_variable: str | None = None,
        lead_months: int | None = None,
    ) -> AccuracySummary:
        """Compute RMSE, MAE, conformal coverage, and per-expert error breakdown."""
        records = self.list_predictions(
            subregion=subregion,
            target_variable=target_variable,
            lead_months=lead_months,
        )
        verified = [r for r in records if r.verification_status == "verified"]
        pending_count = len(records) - len(verified)

        rmse: float | None = None
        mae: float | None = None
        coverage: float | None = None
        expert_errors: dict[str, list[float]] = {}
        expert_weights: dict[str, list[float]] = {}

        for rec in records:
            for exp_name, weight in rec.expert_weights.items():
                expert_weights.setdefault(exp_name, []).append(float(weight))

        if verified:
            sq_errors = [
                (float(r.realized_value) - r.combined_pred) ** 2
                for r in verified
                if r.realized_value is not None
            ]
            abs_errors = [float(r.abs_error) for r in verified if r.abs_error is not None]
            covered_flags = [
                1.0 if r.covered_by_interval else 0.0
                for r in verified
                if r.covered_by_interval is not None
            ]
            if sq_errors:
                rmse = round(math.sqrt(sum(sq_errors) / len(sq_errors)), 6)
            if abs_errors:
                mae = round(sum(abs_errors) / len(abs_errors), 6)
            if covered_flags:
                coverage = round(sum(covered_flags) / len(covered_flags), 6)

            for r in verified:
                if r.realized_value is None:
                    continue
                for exp_name, exp_pred in r.expert_predictions.items():
                    expert_errors.setdefault(exp_name, []).append(
                        abs(float(r.realized_value) - float(exp_pred))
                    )

        per_expert_mae = {
            k: round(sum(vals) / len(vals), 6) for k, vals in sorted(expert_errors.items()) if vals
        }
        per_expert_mean_weight = {
            k: round(sum(vals) / len(vals), 6) for k, vals in sorted(expert_weights.items()) if vals
        }

        return AccuracySummary(
            total_predictions=len(records),
            verified_count=len(verified),
            pending_count=pending_count,
            rmse=rmse,
            mae=mae,
            empirical_coverage=coverage,
            per_expert_mae=per_expert_mae,
            per_expert_mean_weight=per_expert_mean_weight,
            records=records,
        )

    # ------------------------------------------------------------------
    # Query Audit Logs ("Questions Asked")
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_query(row: sqlite3.Row) -> QueryAuditRecord:
        return QueryAuditRecord(
            query_id=str(row["query_id"]),
            asked_at=datetime.fromisoformat(str(row["asked_at"])),
            question_text=str(row["question_text"]),
            parsed_intent=json.loads(row["parsed_intent_json"]),
            data_sources_used=json.loads(row["data_sources_used_json"]),
            model_version=str(row["model_version"]),
            activated_experts=json.loads(row["activated_experts_json"]),
            expert_weights=json.loads(row["expert_weights_json"]),
            summary_answer=str(row["summary_answer"]),
            latency_ms=float(row["latency_ms"]),
            prediction_ids=json.loads(row["prediction_ids_json"]),
            verification_summary=json.loads(row["verification_summary_json"]),
        )

    def _refresh_query_verification_summary(self, query_id: str) -> None:
        with self._connect() as conn:
            pred_rows = conn.execute(
                "SELECT * FROM prediction_records WHERE query_id = ?", (query_id,)
            ).fetchall()
            preds = [self._row_to_prediction(r) for r in pred_rows]
            verified = [p for p in preds if p.verification_status == "verified"]
            summary: dict[str, Any] = {
                "total": len(preds),
                "verified": len(verified),
                "pending": len(preds) - len(verified),
                "status": "verified" if preds and len(verified) == len(preds) else "pending",
            }
            if verified:
                errs = [float(p.abs_error) for p in verified if p.abs_error is not None]
                cov = [1.0 if p.covered_by_interval else 0.0 for p in verified]
                summary["mae"] = round(sum(errs) / len(errs), 4) if errs else None
                summary["coverage"] = round(sum(cov) / len(cov), 4) if cov else None
            conn.execute(
                "UPDATE query_audit_logs SET verification_summary_json = ? WHERE query_id = ?",
                (json.dumps(summary), query_id),
            )

    def log_query(self, payload: QueryAuditCreate) -> QueryAuditRecord:
        """Persist a question audit record along with any nested prediction records."""
        query_id = payload.query_id or f"qry_{uuid.uuid4().hex[:12]}"
        asked_at = payload.asked_at or _utc_now()
        pred_ids = list(payload.prediction_ids)

        for nested in payload.predictions:
            linked = nested.model_copy(update={"query_id": query_id})
            created = self.record_prediction(linked)
            if created.prediction_id not in pred_ids:
                pred_ids.append(created.prediction_id)

        verification_summary = dict(payload.verification_summary)
        if not verification_summary and pred_ids:
            verification_summary = {
                "total": len(pred_ids),
                "verified": 0,
                "pending": len(pred_ids),
                "status": "pending",
            }

        record = QueryAuditRecord(
            query_id=query_id,
            asked_at=asked_at,
            question_text=payload.question_text,
            parsed_intent=payload.parsed_intent,
            data_sources_used=payload.data_sources_used,
            model_version=payload.model_version,
            activated_experts=payload.activated_experts,
            expert_weights=payload.expert_weights,
            summary_answer=payload.summary_answer,
            latency_ms=payload.latency_ms,
            prediction_ids=pred_ids,
            verification_summary=verification_summary,
        )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO query_audit_logs (
                    query_id, asked_at, question_text, parsed_intent_json,
                    data_sources_used_json, model_version, activated_experts_json,
                    expert_weights_json, summary_answer, latency_ms,
                    prediction_ids_json, verification_summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.query_id,
                    record.asked_at.isoformat(),
                    record.question_text,
                    json.dumps(record.parsed_intent),
                    json.dumps(record.data_sources_used),
                    record.model_version,
                    json.dumps(record.activated_experts),
                    json.dumps(record.expert_weights),
                    record.summary_answer,
                    record.latency_ms,
                    json.dumps(record.prediction_ids),
                    json.dumps(record.verification_summary),
                ),
            )
        return record

    def list_queries(
        self,
        *,
        search: str | None = None,
        limit: int = 100,
    ) -> list[QueryAuditRecord]:
        """List recorded Questions Asked audit records, optionally filtered by substring."""
        if search and search.strip():
            like = f"%{search.strip()}%"
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM query_audit_logs
                    WHERE question_text LIKE ? OR summary_answer LIKE ? OR parsed_intent_json LIKE ?
                    ORDER BY asked_at DESC LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
        else:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM query_audit_logs ORDER BY asked_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [self._row_to_query(r) for r in rows]


__all__ = ["ObservatoryStore"]

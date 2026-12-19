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

from geoharvest_ai.contracts.schemas import SpatialSupportType
from geoharvest_ai.contracts.spatial import check_spatial_support_compatibility
from geoharvest_ai.data.cube import (
    ANOMALY_VAR_MAP,
    CORE_VARIABLES,
    compute_standardized_anomalies,
    open_cube_zarr_v3,
)
from geoharvest_ai.data.field_ingest import (
    CANONICAL_PARAMETERS,
    FieldParseReport,
    infer_ladakh_subregion,
    normalize_timestamp_utc,
)
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.ops.schemas import (
    AccuracySummary,
    AlgorithmEvent,
    DatasetPurpose,
    DataSourceConfig,
    DataSourceCoverageStatus,
    DataSourceCreate,
    DataSourceUpdate,
    DownloadVersionSummary,
    FieldCubeComparisonPoint,
    FieldCubeComparisonResult,
    FieldDatasetRecord,
    FieldObservationRecord,
    FieldPurposeAuditRecord,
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

_VALID_DATASET_PURPOSES: frozenset[str] = frozenset(
    {"training", "calibration", "validation", "analysis_only"}
)

_TARGET_ALIAS_TO_PHYSICAL: dict[str, str] = {
    "snow_cover_anomaly": "snow_cover_pct",
    "lst_anomaly": "lst_c",
}


def _normalize_utc_bound(
    val: str | datetime | date | None, *, end_of_day: bool = False
) -> str | None:
    """Normalize a UTC filter boundary to canonical ``YYYY-MM-DDTHH:MM:SSZ``."""
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val.astimezone(UTC) if val.tzinfo is not None else val.replace(tzinfo=UTC)
        return dt.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(val, date):
        suffix = "T23:59:59Z" if end_of_day else "T00:00:00Z"
        return f"{val.isoformat()}{suffix}"
    text = str(val).strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        suffix = "T23:59:59Z" if end_of_day else "T00:00:00Z"
        return f"{text}{suffix}"
    iso_utc, _ = normalize_timestamp_utc(text, "UTC")
    return iso_utc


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
        self.ontology_path = Path(ontology_path or "configs/physical_ontology.yaml")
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
                CREATE TABLE IF NOT EXISTS observatory_settings (key TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS observatory_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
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

                CREATE TABLE IF NOT EXISTS algorithm_events (
                    seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS algorithm_run ON algorithm_events(run_id, seq);
                CREATE TABLE IF NOT EXISTS retrain_models (
                    run_id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    model_json TEXT NOT NULL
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

                CREATE TABLE IF NOT EXISTS field_datasets (
                    dataset_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    instrument_type TEXT NOT NULL,
                    purpose TEXT NOT NULL CHECK (
                        purpose IN ('training', 'calibration', 'validation', 'analysis_only')
                    ),
                    support_type TEXT NOT NULL DEFAULT 'point_aws',
                    subregion_hint TEXT,
                    default_timezone TEXT NOT NULL,
                    timezone_confirmed INTEGER NOT NULL DEFAULT 0,
                    row_count INTEGER NOT NULL DEFAULT 0,
                    valid_row_count INTEGER NOT NULL DEFAULT 0,
                    flagged_row_count INTEGER NOT NULL DEFAULT 0,
                    duplicate_count INTEGER NOT NULL DEFAULT 0,
                    date_start_utc TEXT,
                    date_end_utc TEXT,
                    parameters_json TEXT NOT NULL DEFAULT '[]',
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    purpose_locked INTEGER NOT NULL DEFAULT 0,
                    linked_source_id TEXT,
                    created_at TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS field_observations (
                    obs_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    station_id TEXT NOT NULL,
                    observed_at_utc TEXT NOT NULL,
                    parameter TEXT NOT NULL,
                    raw_value TEXT NOT NULL,
                    raw_unit TEXT,
                    standard_value REAL,
                    standard_unit TEXT NOT NULL,
                    categorical_value TEXT,
                    latitude REAL,
                    longitude REAL,
                    elevation_m REAL,
                    subregion TEXT,
                    qc_status TEXT NOT NULL CHECK (qc_status IN ('valid', 'warning', 'invalid')),
                    qc_flags_json TEXT NOT NULL DEFAULT '[]',
                    is_duplicate INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (dataset_id) REFERENCES field_datasets(dataset_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_field_obs_dedup
                    ON field_observations(dataset_id, station_id, observed_at_utc, parameter);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_field_obs_unique_nondup
                    ON field_observations(dataset_id, station_id, observed_at_utc, parameter)
                    WHERE is_duplicate = 0;
                CREATE INDEX IF NOT EXISTS idx_field_obs_query
                    ON field_observations(parameter, observed_at_utc, station_id);

                CREATE TABLE IF NOT EXISTS field_purpose_audit (
                    audit_id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    old_purpose TEXT NOT NULL,
                    new_purpose TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    changed_at TEXT NOT NULL
                );
                """
            )

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Read a string value from ``observatory_kv``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM observatory_kv WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        return str(row["value"])

    def set_setting(self, key: str, value: str) -> str:
        """Persist a string value in ``observatory_kv``."""
        now_iso = _utc_now().isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO observatory_kv (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now_iso),
            )
        return value

    def get_active_aoi_id(self, default: str = "default_ladakh") -> str:
        """Return the currently selected Observatory AOI identifier."""
        val = self.get_setting("active_aoi_id")
        return val.strip() if val and val.strip() else default

    def set_active_aoi_id(self, aoi_id: str) -> str:
        """Persist the active Observatory AOI identifier."""
        cleaned = aoi_id.strip()
        if not cleaned:
            raise ValueError("aoi_id must be non-empty")
        return self.set_setting("active_aoi_id", cleaned)

    def _seed_default_sources_if_empty(self, seed_path: Path) -> None:
        raw = yaml.safe_load(seed_path.read_text(encoding="utf-8")) or {}
        yaml_version = str(raw.get("version") or "1.0.0")
        stored_version = self.get_setting("catalog_version")
        if stored_version == yaml_version:
            return

        with self._connect() as conn:
            initialized = (
                conn.execute(
                    "SELECT 1 FROM observatory_settings WHERE key='catalog_initialized'"
                ).fetchone()
                is not None
            )
            existing_rows = conn.execute(
                "SELECT source_id, extra_params_json FROM data_sources"
            ).fetchall()

        existing_map: dict[str, dict[str, Any]] = {
            str(r["source_id"]): json.loads(r["extra_params_json"] or "{}")
            for r in existing_rows
        }

        if not initialized and not existing_map:
            for item in raw.get("sources", []):
                payload = DataSourceCreate.model_validate(item)
                self.create_source(payload)
        else:
            # Non-destructive catalog version upgrade: add missing entries and enrich
            # missing metadata keys in extra_params without overwriting user edits.
            now_iso = _utc_now().isoformat()
            for item in raw.get("sources", []):
                payload = DataSourceCreate.model_validate(item)
                if payload.source_id not in existing_map:
                    self.create_source(payload)
                    continue
                current_extra = dict(existing_map[payload.source_id])
                merged = dict(current_extra)
                changed = False
                for k, v in payload.extra_params.items():
                    if k not in merged:
                        merged[k] = v
                        changed = True
                if changed:
                    with self._connect() as conn:
                        conn.execute(
                            """
                            UPDATE data_sources
                            SET extra_params_json = ?, updated_at = ?
                            WHERE source_id = ?
                            """,
                            (json.dumps(merged), now_iso, payload.source_id),
                        )

        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO observatory_settings VALUES ('catalog_initialized')"
            )
        self.set_setting("catalog_version", yaml_version)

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
            for model in conn.execute("SELECT model_json FROM retrain_models"):
                if any(src["source_id"] == source_id for src in json.loads(model[0])["sources"]):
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

            local_start: date | None = None
            local_end: date | None = None
            missing_frac: float | None = None
            latest_qc_score: float | None = None
            if src.provider == "field_observation":
                local_start = src.archive_start_date
                local_end = src.archive_end_date or src.archive_start_date
                total_r = int(src.extra_params.get("row_count") or 0)
                valid_r = int(src.extra_params.get("valid_row_count") or 0)
                flagged_r = int(src.extra_params.get("flagged_row_count") or 0)
                missing_frac = (
                    round(max(0.0, min(1.0, flagged_r / total_r)), 6) if total_r > 0 else 0.0
                )
                latest_qc_score = (
                    round(max(0.0, min(1.0, valid_r / total_r)), 4) if total_r > 0 else 1.0
                )
            else:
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

    def interrupt_stale_runs(self) -> None:
        """Called under the exclusive training lock on application startup."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE retrain_runs SET status='failed', finished_at=?,
                    error_message='Interrupted before retraining completed'
                WHERE finished_at IS NULL AND status IN
                    ('queued','downloading_data','training','evaluating')
            """,
                (_utc_now().isoformat(),),
            )

    def champion_model(self, scope: str) -> dict[str, Any] | None:
        """Return only a previously committed promotion in this target/lead scope."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT model_json FROM retrain_models m JOIN retrain_runs r USING(run_id)
                WHERE m.scope = ? AND r.status = 'promoted' ORDER BY m.rowid DESC LIMIT 1
            """,
                (scope,),
            ).fetchone()
        return dict(json.loads(row[0])) if row else None

    def run_model(self, run_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT model_json FROM retrain_models WHERE run_id=?", (run_id,)
            ).fetchone()
        if not row:
            raise KeyError("No fitted model for this run")
        return dict(json.loads(row[0]))

    def log_algorithms(self, run_id: str, events: Sequence[AlgorithmEvent]) -> None:
        """Commit one reporting interval so readers never see a partially scored fold."""
        stamp = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO algorithm_events(run_id, recorded_at, payload) VALUES (?,?,?)",
                [(run_id, stamp, event.model_dump_json()) for event in events],
            )

    def algorithm_events(self, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT seq, recorded_at, payload FROM algorithm_events "
                "WHERE run_id=? AND seq>? ORDER BY seq LIMIT 2000",
                (run_id, after),
            ).fetchall()
        return [dict(seq=r[0], at=r[1], **json.loads(r[2])) for r in rows]

    def save_retrain_run(
        self, record: RetrainRunRecord, *, model: dict[str, Any] | None = None
    ) -> RetrainRunRecord:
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
            stage = {
                "queued": "scheduler",
                "downloading_data": "sync",
                "training": "cube",
                "evaluating": "metrics",
                "failed": "scheduler",
            }.get(record.status, "gate")
            event = AlgorithmEvent(
                node=stage,
                message=record.error_message or record.promotion_decision or record.status,
                synthetic=model.get("synthetic") if model else None,
            )
            conn.execute(
                "INSERT INTO algorithm_events(run_id, recorded_at, payload) VALUES (?,?,?)",
                (record.run_id, datetime.now(UTC).isoformat(), event.model_dump_json()),
            )
            if model is not None:
                conn.execute(
                    "INSERT INTO retrain_models VALUES (?, ?, ?)",
                    (record.run_id, model["scope"], json.dumps(model, allow_nan=False)),
                )
        return record

    def list_retrain_runs(self, *, limit: int = 50) -> list[RetrainRunRecord]:
        """Return retraining runs ordered newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM retrain_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,)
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

    # ------------------------------------------------------------------
    # Field & Physical Observations Store + 4-Purpose Anti-Leakage Lock
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_field_dataset(row: sqlite3.Row) -> FieldDatasetRecord:
        summary = json.loads(row["summary_json"] or "{}")
        stations_raw = summary.get("stations")
        stations = (
            [str(s) for s in stations_raw]
            if isinstance(stations_raw, list)
            else []
        )
        return FieldDatasetRecord(
            dataset_id=str(row["dataset_id"]),
            name=str(row["name"]),
            instrument_type=row["instrument_type"],
            purpose=row["purpose"],
            support_type=row["support_type"],
            subregion_hint=row["subregion_hint"],
            default_timezone=str(row["default_timezone"]),
            timezone_confirmed=bool(row["timezone_confirmed"]),
            row_count=int(row["row_count"]),
            valid_row_count=int(row["valid_row_count"]),
            flagged_row_count=int(row["flagged_row_count"]),
            duplicate_count=int(row["duplicate_count"]),
            date_start_utc=row["date_start_utc"],
            date_end_utc=row["date_end_utc"],
            parameters=json.loads(row["parameters_json"] or "[]"),
            stations=stations,
            summary=summary,
            purpose_locked=bool(row["purpose_locked"]),
            linked_source_id=row["linked_source_id"],
            created_at=datetime.fromisoformat(str(row["created_at"])),
            archived=bool(row["archived"]),
        )

    @staticmethod
    def _row_to_field_observation(row: sqlite3.Row) -> FieldObservationRecord:
        return FieldObservationRecord(
            obs_id=str(row["obs_id"]),
            dataset_id=str(row["dataset_id"]),
            purpose=row["purpose"],
            station_id=str(row["station_id"]),
            observed_at_utc=str(row["observed_at_utc"]),
            parameter=str(row["parameter"]),
            raw_value=str(row["raw_value"]),
            raw_unit=row["raw_unit"],
            standard_value=(
                float(row["standard_value"]) if row["standard_value"] is not None else None
            ),
            standard_unit=str(row["standard_unit"]),
            categorical_value=row["categorical_value"],
            latitude=float(row["latitude"]) if row["latitude"] is not None else None,
            longitude=float(row["longitude"]) if row["longitude"] is not None else None,
            elevation_m=float(row["elevation_m"]) if row["elevation_m"] is not None else None,
            subregion=row["subregion"],
            qc_status=row["qc_status"],
            qc_flags=json.loads(row["qc_flags_json"] or "[]"),
            is_duplicate=bool(row["is_duplicate"]),
        )

    @staticmethod
    def _row_to_purpose_audit(row: sqlite3.Row) -> FieldPurposeAuditRecord:
        return FieldPurposeAuditRecord(
            audit_id=str(row["audit_id"]),
            dataset_id=str(row["dataset_id"]),
            old_purpose=row["old_purpose"],
            new_purpose=row["new_purpose"],
            reason=str(row["reason"]),
            changed_at=datetime.fromisoformat(str(row["changed_at"])),
        )

    def get_existing_field_observation_keys(
        self, *, include_archived: bool = False
    ) -> set[tuple[str, str, str]]:
        """Return ``(station_id_lower, observed_at_utc, parameter)`` keys for duplicate audits."""
        where = "" if include_archived else "WHERE d.archived = 0 AND o.is_duplicate = 0"
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT LOWER(o.station_id) AS st, o.observed_at_utc, o.parameter
                FROM field_observations o
                JOIN field_datasets d ON o.dataset_id = d.dataset_id
                {where}
                """
            ).fetchall()
        return {(str(r["st"]), str(r["observed_at_utc"]), str(r["parameter"])) for r in rows}

    def ingest_field_dataset(
        self,
        *,
        name: str,
        purpose: DatasetPurpose,
        report: FieldParseReport,
        support_type: SpatialSupportType = "point_aws",
        subregion_hint: str | None = None,
        quarantine_invalid: bool = False,
        skip_duplicates: bool = True,
        dataset_id: str | None = None,
    ) -> FieldDatasetRecord:
        """Persist a reviewed ``FieldParseReport`` and auto-register its Observatory DataSource."""
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValueError("Dataset name must be non-empty.")
        if purpose not in _VALID_DATASET_PURPOSES:
            raise ValueError(f"Unsupported dataset purpose: {purpose!r}")
        if report.timezone_assumed_requires_confirmation:
            raise ValueError(
                "Cannot ingest offset-naive timestamps without explicit timezone confirmation "
                "(timezone_confirmed=True)."
            )
        if report.blocking_errors:
            raise ValueError(
                "Cannot ingest field dataset with unresolved blocking errors: "
                + "; ".join(report.blocking_errors)
            )
        if report.invalid_count > 0 and not quarantine_invalid:
            raise ValueError(
                f"Detected {report.invalid_count} invalid measurement(s); review values or "
                "enable quarantine_invalid=True to commit while quarantining invalid rows."
            )

        rows_to_store = [
            obs for obs in report.observations if not (skip_duplicates and obs.is_duplicate)
        ]
        if not rows_to_store:
            raise ValueError("No non-duplicate observations available to ingest.")

        ds_id = dataset_id or f"fld_{uuid.uuid4().hex[:10]}"
        linked_source_id = f"field_{ds_id}"
        now = _utc_now()

        valid_cnt = sum(1 for o in rows_to_store if o.qc_status == "valid")
        flagged_cnt = sum(1 for o in rows_to_store if o.qc_status != "valid")
        dup_cnt = int(report.duplicate_count)
        params_list = sorted({o.parameter for o in rows_to_store})
        stations_list = sorted({o.station_id for o in rows_to_store})
        times_sorted = sorted(o.observed_at_utc for o in rows_to_store)
        date_start_utc = times_sorted[0]
        date_end_utc = times_sorted[-1]

        summary_payload: dict[str, Any] = {
            "stations": stations_list,
            "parameters": {
                k: v.model_dump(mode="json") for k, v in report.summary_stats.items()
            },
            "unit_conversions": list(report.unit_conversions),
            "warnings": list(report.warnings),
            "detected_format": report.detected_format,
            "quarantined_invalid": quarantine_invalid,
        }

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO field_datasets (
                    dataset_id, name, instrument_type, purpose, support_type, subregion_hint,
                    default_timezone, timezone_confirmed, row_count, valid_row_count,
                    flagged_row_count, duplicate_count, date_start_utc, date_end_utc,
                    parameters_json, summary_json, purpose_locked, linked_source_id,
                    created_at, archived
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 0)
                """,
                (
                    ds_id,
                    cleaned_name,
                    report.instrument_type,
                    purpose,
                    support_type,
                    subregion_hint,
                    report.default_timezone,
                    int(report.timezone_confirmed),
                    len(rows_to_store),
                    valid_cnt,
                    flagged_cnt,
                    dup_cnt,
                    date_start_utc,
                    date_end_utc,
                    json.dumps(params_list),
                    json.dumps(summary_payload),
                    linked_source_id,
                    now.isoformat(),
                ),
            )
            conn.executemany(
                """
                INSERT INTO field_observations (
                    obs_id, dataset_id, station_id, observed_at_utc, parameter,
                    raw_value, raw_unit, standard_value, standard_unit, categorical_value,
                    latitude, longitude, elevation_m, subregion, qc_status,
                    qc_flags_json, is_duplicate
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f"obs_{uuid.uuid4().hex[:12]}",
                        ds_id,
                        obs.station_id,
                        obs.observed_at_utc,
                        obs.parameter,
                        obs.raw_value,
                        obs.raw_unit,
                        obs.standard_value,
                        obs.standard_unit,
                        obs.categorical_value,
                        obs.latitude,
                        obs.longitude,
                        obs.elevation_m,
                        obs.subregion or subregion_hint,
                        obs.qc_status,
                        json.dumps(obs.qc_flags),
                        int(obs.is_duplicate),
                    )
                    for obs in rows_to_store
                ],
            )

        # Auto-register or update linked Observatory DataSource (first-class ground source)
        start_dt = date.fromisoformat(date_start_utc[:10])
        end_dt = date.fromisoformat(date_end_utc[:10])
        source_extra: dict[str, Any] = {
            "category": "ground_observations",
            "field_dataset_id": ds_id,
            "instrument_type": report.instrument_type,
            "purpose": purpose,
            "support_type": support_type,
            "stations": stations_list,
            "row_count": len(rows_to_store),
            "valid_row_count": valid_cnt,
            "flagged_row_count": flagged_cnt,
        }
        try:
            self.get_source(linked_source_id)
            self.update_source(
                linked_source_id,
                DataSourceUpdate(
                    name=f"{cleaned_name} [{report.instrument_type} · {purpose}]",
                    variables=params_list,
                    archive_start_date=start_dt,
                    archive_end_date=end_dt,
                    requires_spatial_aggregation=True,
                    extra_params=source_extra,
                ),
            )
        except KeyError:
            self.create_source(
                DataSourceCreate(
                    source_id=linked_source_id,
                    name=f"{cleaned_name} [{report.instrument_type} · {purpose}]",
                    provider="field_observation",
                    asset_id=f"field_dataset://{ds_id}",
                    variables=params_list,
                    band_mapping={p: CANONICAL_PARAMETERS[p].canonical_unit for p in params_list},
                    spatial_resolution=support_type,
                    temporal_cadence="field_observation",
                    archive_start_date=start_dt,
                    archive_end_date=end_dt,
                    latency_days=0,
                    aoi_default="default_ladakh",
                    enabled=True,
                    requires_spatial_aggregation=True,
                    extra_params=source_extra,
                )
            )

        return self.get_field_dataset(ds_id)

    def list_field_datasets(
        self,
        *,
        purpose: DatasetPurpose | None = None,
        include_archived: bool = False,
    ) -> list[FieldDatasetRecord]:
        """List persisted physical/field datasets ordered newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if not include_archived:
            clauses.append("archived = 0")
        if purpose is not None:
            if purpose not in _VALID_DATASET_PURPOSES:
                raise ValueError(f"Unsupported dataset purpose: {purpose!r}")
            clauses.append("purpose = ?")
            params.append(purpose)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM field_datasets {where} ORDER BY created_at DESC, dataset_id ASC",
                params,
            ).fetchall()
        return [self._row_to_field_dataset(r) for r in rows]

    def get_field_dataset(self, dataset_id: str) -> FieldDatasetRecord:
        """Fetch one persisted field dataset by ID or raise ``KeyError``."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM field_datasets WHERE dataset_id = ?", (dataset_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown field dataset: {dataset_id!r}")
        return self._row_to_field_dataset(row)

    def lock_field_dataset_purpose(self, dataset_id: str) -> FieldDatasetRecord:
        """Mark a dataset's purpose as locked (e.g., once used in verification runs)."""
        self.get_field_dataset(dataset_id)
        with self._connect() as conn:
            conn.execute(
                "UPDATE field_datasets SET purpose_locked = 1 WHERE dataset_id = ?",
                (dataset_id,),
            )
        return self.get_field_dataset(dataset_id)

    def update_field_dataset_purpose(
        self,
        dataset_id: str,
        new_purpose: DatasetPurpose,
        *,
        reason: str = "",
        force_unlock: bool = False,
    ) -> tuple[FieldDatasetRecord, FieldPurposeAuditRecord]:
        """Change a dataset's purpose with strict audit logging and validation-lock guard."""
        if new_purpose not in _VALID_DATASET_PURPOSES:
            raise ValueError(f"Unsupported dataset purpose: {new_purpose!r}")
        existing = self.get_field_dataset(dataset_id)
        if existing.purpose == "validation" and existing.purpose_locked:
            if not force_unlock or not reason.strip():
                raise ValueError(
                    f"Validation dataset {dataset_id!r} is locked after verification usage; "
                    "explicit force_unlock=True and a non-empty audit reason are required."
                )

        now = _utc_now()
        audit_id = f"paud_{uuid.uuid4().hex[:10]}"
        audit_reason = reason.strip() or f"Purpose updated {existing.purpose} -> {new_purpose}"

        with self._connect() as conn:
            conn.execute(
                "UPDATE field_datasets SET purpose = ? WHERE dataset_id = ?",
                (new_purpose, dataset_id),
            )
            conn.execute(
                """
                INSERT INTO field_purpose_audit (
                    audit_id, dataset_id, old_purpose, new_purpose, reason, changed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    dataset_id,
                    existing.purpose,
                    new_purpose,
                    audit_reason,
                    now.isoformat(),
                ),
            )

        if existing.linked_source_id:
            try:
                src = self.get_source(existing.linked_source_id)
                updated_extra = dict(src.extra_params)
                updated_extra["purpose"] = new_purpose
                self.update_source(
                    existing.linked_source_id,
                    DataSourceUpdate(
                        name=f"{existing.name} [{existing.instrument_type} · {new_purpose}]",
                        extra_params=updated_extra,
                    ),
                )
            except KeyError:
                pass

        audit = FieldPurposeAuditRecord(
            audit_id=audit_id,
            dataset_id=dataset_id,
            old_purpose=existing.purpose,
            new_purpose=new_purpose,
            reason=audit_reason,
            changed_at=now,
        )
        return self.get_field_dataset(dataset_id), audit

    def list_field_purpose_audits(
        self, dataset_id: str | None = None
    ) -> list[FieldPurposeAuditRecord]:
        """List immutable audit records for field dataset purpose updates."""
        with self._connect() as conn:
            if dataset_id:
                rows = conn.execute(
                    "SELECT * FROM field_purpose_audit WHERE dataset_id = ? "
                    "ORDER BY changed_at DESC, audit_id ASC",
                    (dataset_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM field_purpose_audit ORDER BY changed_at DESC, audit_id ASC"
                ).fetchall()
        return [self._row_to_purpose_audit(r) for r in rows]

    def delete_field_dataset(
        self, dataset_id: str, *, archive_only: bool = False
    ) -> dict[str, str]:
        """Delete or safely archive a field dataset and its linked Observatory data source."""
        ds = self.get_field_dataset(dataset_id)
        should_archive = archive_only or ds.purpose_locked
        if not should_archive and ds.linked_source_id:
            should_archive = self._source_is_referenced_in_audit(ds.linked_source_id)

        if should_archive:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE field_datasets SET archived = 1 WHERE dataset_id = ?",
                    (dataset_id,),
                )
            if ds.linked_source_id:
                try:
                    self.update_source(ds.linked_source_id, DataSourceUpdate(enabled=False))
                    with self._connect() as conn:
                        conn.execute(
                            "UPDATE data_sources SET archived = 1, enabled = 0 WHERE source_id = ?",
                            (ds.linked_source_id,),
                        )
                except KeyError:
                    pass
            return {"dataset_id": dataset_id, "action": "archived"}

        with self._connect() as conn:
            conn.execute("DELETE FROM field_observations WHERE dataset_id = ?", (dataset_id,))
            conn.execute("DELETE FROM field_datasets WHERE dataset_id = ?", (dataset_id,))
        if ds.linked_source_id:
            try:
                self.delete_source(ds.linked_source_id)
            except KeyError:
                pass
        return {"dataset_id": dataset_id, "action": "deleted"}

    def query_field_observations(
        self,
        allowed_purposes: Sequence[DatasetPurpose],
        *,
        parameter: str | None = None,
        station_id: str | None = None,
        dataset_id: str | None = None,
        start_utc: str | datetime | date | None = None,
        end_utc: str | datetime | date | None = None,
        valid_only: bool = True,
        include_duplicates: bool = False,
        include_archived: bool = False,
    ) -> list[FieldObservationRecord]:
        """Query persisted observations strictly filtered to ``allowed_purposes``."""
        purposes = list(dict.fromkeys(allowed_purposes))
        if not purposes:
            raise ValueError("allowed_purposes must be non-empty")
        for p in purposes:
            if p not in _VALID_DATASET_PURPOSES:
                raise ValueError(f"Unsupported dataset purpose in allowed_purposes: {p!r}")

        placeholders = ", ".join("?" for _ in purposes)
        clauses: list[str] = [f"d.purpose IN ({placeholders})"]
        params: list[Any] = list(purposes)

        if not include_archived:
            clauses.append("d.archived = 0")
        if valid_only:
            clauses.append("o.qc_status != 'invalid'")
        if not include_duplicates:
            clauses.append("o.is_duplicate = 0")
        if parameter:
            clauses.append("o.parameter = ?")
            params.append(parameter)
        if station_id:
            clauses.append("o.station_id = ?")
            params.append(station_id)
        if dataset_id:
            clauses.append("o.dataset_id = ?")
            params.append(dataset_id)

        start_iso = _normalize_utc_bound(start_utc, end_of_day=False)
        end_iso = _normalize_utc_bound(end_utc, end_of_day=True)
        if start_iso is not None:
            clauses.append("o.observed_at_utc >= ?")
            params.append(start_iso)
        if end_iso is not None:
            clauses.append("o.observed_at_utc <= ?")
            params.append(end_iso)

        where = " AND ".join(clauses)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT o.*, d.purpose AS purpose
                FROM field_observations o
                JOIN field_datasets d ON o.dataset_id = d.dataset_id
                WHERE {where}
                ORDER BY o.observed_at_utc ASC, o.station_id ASC, o.parameter ASC, o.obs_id ASC
                """,
                params,
            ).fetchall()
        return [self._row_to_field_observation(r) for r in rows]

    def get_training_field_observations(
        self,
        *,
        cutoff_utc: str | datetime | date,
        parameter: str | None = None,
        station_id: str | None = None,
        start_utc: str | datetime | date | None = None,
        valid_only: bool = True,
    ) -> list[FieldObservationRecord]:
        """Return ONLY ``purpose='training'`` observations with ``observed_at_utc <= cutoff``."""
        return self.query_field_observations(
            ("training",),
            parameter=parameter,
            station_id=station_id,
            start_utc=start_utc,
            end_utc=cutoff_utc,
            valid_only=valid_only,
        )

    def get_calibration_field_observations(
        self,
        *,
        cutoff_utc: str | datetime | date,
        parameter: str | None = None,
        station_id: str | None = None,
        start_utc: str | datetime | date | None = None,
        valid_only: bool = True,
    ) -> list[FieldObservationRecord]:
        """Return ONLY ``purpose='calibration'`` observations with ``observed_at_utc <= cutoff``."""
        return self.query_field_observations(
            ("calibration",),
            parameter=parameter,
            station_id=station_id,
            start_utc=start_utc,
            end_utc=cutoff_utc,
            valid_only=valid_only,
        )

    def get_validation_field_observations(
        self,
        *,
        parameter: str | None = None,
        station_id: str | None = None,
        start_utc: str | datetime | date | None = None,
        end_utc: str | datetime | date | None = None,
        valid_only: bool = True,
    ) -> list[FieldObservationRecord]:
        """Return ONLY ``purpose='validation'`` held-out verification observations."""
        return self.query_field_observations(
            ("validation",),
            parameter=parameter,
            station_id=station_id,
            start_utc=start_utc,
            end_utc=end_utc,
            valid_only=valid_only,
        )

    def compare_field_against_cube(
        self,
        cube_path: Path | str,
        *,
        dataset_id: str | None = None,
        station_id: str | None = None,
        parameter: str | None = None,
        subregion: str | None = None,
        elevation_m: float | None = None,
        cutoff_utc: str | datetime | date | None = None,
        aggregated_to_target: bool = True,
    ) -> FieldCubeComparisonResult:
        """Compare monthly aggregated field station observations against a Phase 1 Zarr v3 cube."""
        return compare_field_against_cube(
            self,
            cube_path,
            dataset_id=dataset_id,
            station_id=station_id,
            parameter=parameter,
            subregion=subregion,
            elevation_m=elevation_m,
            cutoff_utc=cutoff_utc,
            aggregated_to_target=aggregated_to_target,
        )


def compare_field_against_cube(
    store: ObservatoryStore,
    cube_path: Path | str,
    *,
    dataset_id: str | None = None,
    station_id: str | None = None,
    parameter: str | None = None,
    subregion: str | None = None,
    elevation_m: float | None = None,
    cutoff_utc: str | datetime | date | None = None,
    aggregated_to_target: bool = True,
) -> FieldCubeComparisonResult:
    """Align monthly field observations against a matched ``(subregion, elevation_band)`` cube.

    Explicitly enforces Phase 1 ``check_spatial_support_compatibility`` and returns bias, RMSE,
    MAE, Pearson correlation, and monthly paired discrepancy series.
    """
    if dataset_id is None and (station_id is None or parameter is None):
        raise ValueError("Provide dataset_id or both station_id and parameter.")

    path = Path(cube_path)
    if not path.exists():
        raise FileNotFoundError(f"Zarr v3 cube not found: {path}")

    dataset: FieldDatasetRecord | None = None
    obs_support: SpatialSupportType = "point_aws"
    if dataset_id is not None:
        dataset = store.get_field_dataset(dataset_id)
        obs_support = dataset.support_type

    ds = open_cube_zarr_v3(path).load()
    try:
        cube_vars = {str(v) for v in ds.data_vars}
        chosen_param = parameter
        if chosen_param is None and dataset is not None:
            for cand in dataset.parameters:
                if cand in cube_vars:
                    chosen_param = cand
                    break
        if chosen_param is None:
            raise ValueError(
                "No overlapping physical parameter found between field dataset and cube "
                f"(cube variables: {sorted(cube_vars)})."
            )
        if chosen_param not in cube_vars:
            raise ValueError(
                f"Parameter {chosen_param!r} is not present in cube variables: {sorted(cube_vars)}"
            )

        all_purposes: tuple[DatasetPurpose, ...] = (
            ("training", "calibration", "validation", "analysis_only")
            if dataset is None
            else (dataset.purpose,)
        )
        obs_rows = store.query_field_observations(
            all_purposes,
            parameter=chosen_param,
            station_id=station_id,
            dataset_id=dataset_id,
            end_utc=cutoff_utc,
            valid_only=True,
        )
        numeric_obs = [
            o
            for o in obs_rows
            if o.standard_value is not None and math.isfinite(o.standard_value)
        ]
        if not numeric_obs:
            raise ValueError(
                f"No valid numeric observations found for parameter={chosen_param!r}"
                + (f", dataset_id={dataset_id!r}" if dataset_id else "")
                + (f", station_id={station_id!r}" if station_id else "")
            )

        # Resolve spatial unit match (subregion + elevation_band)
        lats = [o.latitude for o in numeric_obs if o.latitude is not None]
        lons = [o.longitude for o in numeric_obs if o.longitude is not None]
        elevs = [o.elevation_m for o in numeric_obs if o.elevation_m is not None]
        mean_lat = sum(lats) / len(lats) if lats else None
        mean_lon = sum(lons) / len(lons) if lons else None
        eff_elev = elevation_m if elevation_m is not None else (
            sum(elevs) / len(elevs) if elevs else None
        )

        obs_subregions = [o.subregion for o in numeric_obs if o.subregion]
        eff_subregion = (
            subregion
            or (obs_subregions[0] if obs_subregions else None)
            or (dataset.subregion_hint if dataset else None)
            or infer_ladakh_subregion(
                station_id=station_id or numeric_obs[0].station_id,
                latitude=mean_lat,
                longitude=mean_lon,
            )
        )

        unit_ids = [str(u) for u in ds.coords["unit_id"].values]
        unit_subs = [str(s) for s in ds.coords["subregion"].values]
        elev_lows = ds.coords["elev_low_m"].to_numpy().astype(np.float64)
        elev_highs = ds.coords["elev_high_m"].to_numpy().astype(np.float64)
        c_lats = ds.coords["centroid_lat"].to_numpy().astype(np.float64)
        c_lons = ds.coords["centroid_lon"].to_numpy().astype(np.float64)

        candidate_idxs = [
            idx
            for idx, sub in enumerate(unit_subs)
            if eff_subregion is not None and sub.lower() == eff_subregion.lower()
        ]
        if not candidate_idxs:
            if mean_lat is not None and mean_lon is not None:
                dists = (c_lats - mean_lat) ** 2 + (c_lons - mean_lon) ** 2
                nearest_sub = unit_subs[int(np.argmin(dists))]
                candidate_idxs = [i for i, s in enumerate(unit_subs) if s == nearest_sub]
            else:
                candidate_idxs = list(range(len(unit_ids)))

        if eff_elev is not None:
            enclosed = [
                i for i in candidate_idxs if elev_lows[i] <= eff_elev <= elev_highs[i]
            ]
            if enclosed:
                matched_idx = enclosed[0]
            else:
                matched_idx = min(
                    candidate_idxs,
                    key=lambda i: abs(0.5 * (elev_lows[i] + elev_highs[i]) - eff_elev),
                )
        else:
            # Default to lowest valley elevation band within the matched subregion
            matched_idx = min(candidate_idxs, key=lambda i: float(elev_lows[i]))

        matched_uid = unit_ids[matched_idx]
        matched_sub = unit_subs[matched_idx]
        matched_band = (int(elev_lows[matched_idx]), int(elev_highs[matched_idx]))

        # Enforce Phase 1 spatial support matching law
        target_support: SpatialSupportType = "elevation_band"
        compatible, base_support_note = check_spatial_support_compatibility(
            obs_support,
            target_support,
            aggregated_to_target=aggregated_to_target,
        )
        unique_stations = sorted({o.station_id for o in numeric_obs})
        if obs_support == "point_aws" and compatible:
            support_note = (
                f"{base_support_note} Aggregated {len(unique_stations)} point station(s) "
                f"({', '.join(unique_stations[:3])}) to monthly values and matched to "
                f"{matched_uid} ({matched_sub}, {matched_band[0]}-{matched_band[1]} m); "
                "point-vs-elevation-band representativeness caveats apply."
            )
        else:
            support_note = base_support_note

        # Aggregate field observations by calendar month (YYYY-MM-01)
        by_month: dict[str, list[float]] = {}
        for obs in numeric_obs:
            month_key = f"{obs.observed_at_utc[:7]}-01"
            by_month.setdefault(month_key, []).append(float(obs.standard_value or 0.0))

        times = pd.DatetimeIndex(ds.coords["time"].values)
        cube_by_month = {ts.date().isoformat(): ts for ts in times}

        series: list[FieldCubeComparisonPoint] = []
        for month_key in sorted(by_month):
            if month_key not in cube_by_month:
                continue
            cube_val = float(
                ds[chosen_param].sel(time=cube_by_month[month_key], unit_id=matched_uid).item()
            )
            if not math.isfinite(cube_val):
                continue
            vals = by_month[month_key]
            # Accumulated precipitation sums over the month; all other variables average
            agg_val = sum(vals) if chosen_param == "precip_mm" else (sum(vals) / len(vals))
            diff = agg_val - cube_val
            series.append(
                FieldCubeComparisonPoint(
                    month=month_key,
                    field_mean=round(agg_val, 6),
                    field_count=len(vals),
                    cube_value=round(cube_val, 6),
                    diff=round(diff, 6),
                )
            )

        bias: float | None = None
        rmse: float | None = None
        mae: float | None = None
        corr: float | None = None
        if series:
            f_arr = np.array([pt.field_mean for pt in series], dtype=np.float64)
            c_arr = np.array([pt.cube_value for pt in series], dtype=np.float64)
            d_arr = f_arr - c_arr
            bias = round(float(np.mean(d_arr)), 6)
            mae = round(float(np.mean(np.abs(d_arr))), 6)
            rmse = round(float(np.sqrt(np.mean(d_arr**2))), 6)
            if len(series) >= 2 and float(np.std(f_arr)) > 1e-9 and float(np.std(c_arr)) > 1e-9:
                corr_val = float(np.corrcoef(f_arr, c_arr)[0, 1])
                if math.isfinite(corr_val):
                    corr = round(corr_val, 6)

        unit_label = (
            CANONICAL_PARAMETERS[chosen_param].canonical_unit
            if chosen_param in CANONICAL_PARAMETERS
            else numeric_obs[0].standard_unit
        )

        return FieldCubeComparisonResult(
            dataset_id=dataset_id,
            station_id=station_id or (unique_stations[0] if len(unique_stations) == 1 else None),
            parameter=chosen_param,
            unit=unit_label,
            cube_path=str(path),
            matched_unit_id=matched_uid,
            matched_subregion=matched_sub,
            matched_elevation_band_m=matched_band,
            obs_support=obs_support,
            target_support=target_support,
            spatial_support_compatible=compatible,
            support_note=support_note,
            n_paired_months=len(series),
            bias=bias,
            rmse=rmse,
            mae=mae,
            correlation=corr,
            series=series,
        )
    finally:
        ds.close()


__all__ = ["ObservatoryStore", "compare_field_against_cube"]

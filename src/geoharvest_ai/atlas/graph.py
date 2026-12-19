"""Compiled LangGraph scientific orchestrator for GeoHarvest Atlas (Phase 6)."""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, TypedDict

import numpy as np
import pandas as pd
import xarray as xr
import yaml
from langgraph.graph import END, START, StateGraph

import geoharvest_ai.experts  # noqa: F401  # ensure all Phase 3/4 experts are registered
import geoharvest_ai.neurons  # noqa: F401  # ensure all Phase 1/2 neurons are registered
from geoharvest_ai.atlas.ollama_client import (
    OllamaStructuredClient,
    verify_explanation_grounding,
)
from geoharvest_ai.atlas.rag import HybridScientificRAG
from geoharvest_ai.atlas.schemas import (
    AtlasAskRequest,
    AtlasAskResponse,
    AtlasForecastRequest,
    AtlasForecastResponse,
    LLMMode,
    ParsedAtlasQuery,
    normalize_subregions,
)
from geoharvest_ai.atlas.vram_manager import VRAMManager
from geoharvest_ai.causal.pcmci_runner import run_regime_causal_discovery
from geoharvest_ai.contracts.schemas import (
    ExpertForecast,
    NeuronInput,
    SpatialUnit,
    TargetVariable,
)
from geoharvest_ai.data.cube import open_cube_zarr_v3
from geoharvest_ai.experts.base import (
    TARGET_TO_PHYSICAL,
    BaseExpert,
    month_to_season,
    resolve_source_availability,
)
from geoharvest_ai.experts.registry import create_expert
from geoharvest_ai.hindcast.runner import (
    _is_expert_available,
    _split_flag_counts,
    add_rolling_past_expert_errors,
)
from geoharvest_ai.knowledge.ontology import PhysicalKnowledgeGraph
from geoharvest_ai.meta.calibration import (
    AdaptiveSplitConformalCalibrator,
    apply_physical_guardrails,
)
from geoharvest_ai.meta.combiners import (
    BaseMetaCombiner,
    EqualWeightCombiner,
    FFORMAContextualCombiner,
    PhysicsConstrainedDynamicCombiner,
    RegularizedStackingCombiner,
)
from geoharvest_ai.meta.schemas import (
    FIVE_PATHWAY_EXPERTS,
    SIX_PHYSICS_EXPERTS,
    MetaExperimentId,
)
from geoharvest_ai.neurons.sensor_qc import SensorQCNeuron
from geoharvest_ai.ops.schemas import (
    DataSourceConfig,
    FieldDatasetRecord,
    PredictionCreate,
    QueryAuditCreate,
)
from geoharvest_ai.ops.store import ObservatoryStore, compare_field_against_cube

logger = logging.getLogger("geoharvest_ai.atlas.graph")


class AtlasGraphState(TypedDict, total=False):
    """Typed LangGraph state flowing through the 6-stage GeoHarvest Atlas pipeline."""

    query_id: str
    question: str
    cube_path: str | None
    requested_issuance_date: date | None
    include_gnn: bool
    log_to_observatory: bool
    t0_perf: float
    vram_start_idx: int

    parsed_query: ParsedAtlasQuery
    llm_mode: LLMMode
    resolved_issuance_date: date
    execution_plan: list[str]
    data_sources_used: list[dict[str, Any]]
    qc_summary: dict[str, Any]

    experiment_id: MetaExperimentId
    forecasts: list[dict[str, Any]]
    comparison_result: dict[str, Any] | None
    causal_drivers: list[dict[str, Any]]
    observatory_status: dict[str, Any] | None

    citations: list[dict[str, Any]]
    scientific_explanation: str
    grounding_verified: bool
    logged_prediction_ids: list[str]


def _add_months(dt: date, months: int) -> date:
    return (pd.Timestamp(dt) + pd.DateOffset(months=int(months))).date()


def _extract_spatial_units(ds: xr.Dataset) -> list[SpatialUnit]:
    units: list[SpatialUnit] = []
    for idx in range(ds.sizes["unit_id"]):
        units.append(
            SpatialUnit(
                unit_id=str(ds.coords["unit_id"].values[idx]),
                basin=str(ds.coords["basin"].values[idx]),
                subregion=str(ds.coords["subregion"].values[idx]),
                elevation_band_m=(
                    int(ds.coords["elev_low_m"].values[idx]),
                    int(ds.coords["elev_high_m"].values[idx]),
                ),
                area_km2=float(ds.coords["area_km2"].values[idx]),
                centroid_lat=float(ds.coords["centroid_lat"].values[idx]),
                centroid_lon=float(ds.coords["centroid_lon"].values[idx]),
            )
        )
    return units


def _load_yaml_data_sources(yaml_path: Path | str) -> list[DataSourceConfig]:
    """Load seed data source definitions directly from YAML without touching SQLite."""
    path = Path(yaml_path)
    if not path.is_file():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return []
    now_dt = pd.Timestamp.now(tz="UTC").to_pydatetime()
    items = raw.get("sources") or raw.get("data_sources") or []
    configs: list[DataSourceConfig] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        payload = dict(entry)
        payload.setdefault("created_at", now_dt)
        payload.setdefault("updated_at", now_dt)
        payload.setdefault("archived", False)
        try:
            configs.append(DataSourceConfig.model_validate(payload))
        except Exception:
            continue
    return configs


def _build_feature_row(
    *,
    ds_slice: xr.Dataset,
    unit_ids: list[str],
    unit_meta: dict[str, dict[str, Any]],
    issue_dt: date,
    target_dt: date,
    lead_months: int,
    target_variable: TargetVariable,
    expert_names: Sequence[str],
    preds_by_expert: dict[str, dict[str, ExpertForecast]],
    pre_launch_vars: set[str],
    qc_scores: dict[str, float],
    qc_flagged: set[str],
    clim_mean: dict[tuple[str, int], float],
    clim_std: dict[tuple[str, int], float],
    obs_raw_arr: np.ndarray | None = None,
) -> list[dict[str, Any]]:
    """Construct issuance-time meta-feature rows matching Phase 4/5 schema contracts."""
    tgt_month = int(target_dt.month)
    tgt_season = month_to_season(tgt_month)
    issue_ts = pd.Timestamp(issue_dt)
    target_ts = pd.Timestamp(target_dt)

    def _safe_arr(var: str) -> np.ndarray:
        if var in ds_slice.data_vars:
            return ds_slice[var].sel(unit_id=unit_ids).to_numpy().astype(np.float64)
        return np.full(len(unit_ids), np.nan, dtype=np.float64)

    cf_arr = _safe_arr("cloud_fraction")
    ndsi_arr = _safe_arr("ndsi")
    sar_arr = _safe_arr("sar_wet_snow")
    lst_arr = _safe_arr("lst_c")
    seas5_arr = _safe_arr("seas5_snow_anom")
    wd_arr = _safe_arr("wd_index")
    solar_arr = _safe_arr("solar_rad_wm2")

    rows: list[dict[str, Any]] = []
    for u_pos, uid in enumerate(unit_ids):
        umeta = unit_meta[uid]
        cf_raw = float(cf_arr[u_pos])
        cloud_frac = float(np.clip(cf_raw, 0.0, 1.0)) if math.isfinite(cf_raw) else 1.0
        optical_avail = (
            ("ndsi" not in pre_launch_vars)
            and math.isfinite(float(ndsi_arr[u_pos]))
            and cloud_frac <= 0.8
        )
        sar_avail = ("sar_wet_snow" not in pre_launch_vars) and math.isfinite(float(sar_arr[u_pos]))
        lst_avail = ("lst_c" not in pre_launch_vars) and math.isfinite(float(lst_arr[u_pos]))
        seas5_avail = ("seas5_snow_anom" not in pre_launch_vars) and math.isfinite(
            float(seas5_arr[u_pos])
        )
        wd_avail = ("wd_index" not in pre_launch_vars) and math.isfinite(float(wd_arr[u_pos]))
        solar_avail = ("solar_rad_wm2" not in pre_launch_vars) and math.isfinite(
            float(solar_arr[u_pos])
        )
        missing_mod_count = sum(
            1
            for flag in (optical_avail, sar_avail, lst_avail, seas5_avail, wd_avail, solar_avail)
            if not flag
        )

        c_mu = clim_mean[(uid, tgt_month)]
        c_sd = clim_std[(uid, tgt_month)]
        row: dict[str, Any] = {
            "target_variable": target_variable,
            "issuance_date": issue_ts,
            "target_date": target_ts,
            "lead_months": int(lead_months),
            "unit_id": uid,
            "subregion": str(umeta["subregion"]),
            "elev_mid_m": float(umeta["elev_mid_km"]) * 1000.0,
            "season": tgt_season,
            "target_month": tgt_month,
            "cloud_fraction_at_issue": cloud_frac,
            "optical_available_at_issue": bool(optical_avail),
            "sar_available_at_issue": bool(sar_avail),
            "missing_modality_count": int(missing_mod_count),
            "sensor_qc_score_at_issue": float(qc_scores.get(uid, 1.0)),
            "sensor_qc_flagged_at_issue": bool(uid in qc_flagged),
            "obs_clim_mean": float(c_mu),
            "obs_clim_std": float(c_sd),
        }

        for exp_name in expert_names:
            fc = preds_by_expert[exp_name][uid]
            p_viol, adv_cnt = _split_flag_counts(fc.physics_flags)
            row[f"pred_{exp_name}"] = float(fc.point_pred)
            row[f"std_{exp_name}"] = float(fc.pred_std)
            row[f"available_{exp_name}"] = _is_expert_available(exp_name, fc)
            row[f"phys_viol_count_{exp_name}"] = int(p_viol)
            row[f"advisory_count_{exp_name}"] = int(adv_cnt)

        if obs_raw_arr is not None:
            obs_raw = float(obs_raw_arr[u_pos])
            obs_anom = (
                (obs_raw - c_mu) / (c_sd if c_sd > 1e-6 else 1.0)
                if math.isfinite(obs_raw)
                else float("nan")
            )
            row["obs_target_anomaly"] = float(obs_anom)
        else:
            row["obs_target_anomaly"] = float("nan")
        rows.append(row)
    return rows


class AtlasOrchestrator:
    """End-to-end LangGraph scientific orchestrator uniting Phases 1–5, 2.5, 2.7, and 6."""

    def __init__(
        self,
        *,
        vram_manager: VRAMManager | None = None,
        ollama_client: OllamaStructuredClient | None = None,
        rag: HybridScientificRAG | None = None,
        store: ObservatoryStore | None = None,
        ontology_path: Path | str = "configs/physical_ontology.yaml",
        data_sources_path: Path | str = "configs/data_sources.yaml",
        default_cube_path: Path | str | None = None,
        gnn_epochs: int = 6,
        calibration_months: int = 18,
        seed: int = 42,
    ) -> None:
        self.vram = vram_manager or VRAMManager(dry_run=False)
        self.ollama = ollama_client or OllamaStructuredClient(fallback_when_offline=True)
        self.rag = rag or HybridScientificRAG.from_default_corpus(ontology_path=ontology_path)
        self.store = store
        self.ontology_path = Path(ontology_path)
        self.data_sources_path = Path(data_sources_path)
        self.default_cube_path = Path(default_cube_path) if default_cube_path is not None else None
        self.gnn_epochs = max(1, int(gnn_epochs))
        self.calibration_months = max(6, int(calibration_months))
        self.seed = int(seed)
        self.kg = PhysicalKnowledgeGraph.from_yaml(self.ontology_path)
        self._graph = self._compile_graph()

    def _compile_graph(self) -> Any:
        builder: StateGraph[AtlasGraphState] = StateGraph(AtlasGraphState)
        builder.add_node("parse_query", self._parse_query_node)
        builder.add_node("symbolic_preflight", self._symbolic_preflight_node)
        builder.add_node("execute_forecast", self._execute_forecast_node)
        builder.add_node("execute_field_comparison", self._execute_field_comparison_node)
        builder.add_node("execute_causal_analysis", self._execute_causal_analysis_node)
        builder.add_node("execute_observatory_status", self._execute_observatory_status_node)
        builder.add_node("retrieve_literature", self._retrieve_literature_node)
        builder.add_node("explain_and_verify", self._explain_and_verify_node)
        builder.add_node("log_to_observatory", self._log_to_observatory_node)

        builder.add_edge(START, "parse_query")
        builder.add_edge("parse_query", "symbolic_preflight")
        builder.add_conditional_edges(
            "symbolic_preflight",
            self._route_by_intent,
            {
                "seasonal_forecast": "execute_forecast",
                "field_vs_cube_comparison": "execute_field_comparison",
                "causal_driver_analysis": "execute_causal_analysis",
                "system_observatory_status": "execute_observatory_status",
            },
        )
        builder.add_edge("execute_forecast", "retrieve_literature")
        builder.add_edge("execute_field_comparison", "retrieve_literature")
        builder.add_edge("execute_causal_analysis", "retrieve_literature")
        builder.add_edge("execute_observatory_status", "retrieve_literature")
        builder.add_edge("retrieve_literature", "explain_and_verify")
        builder.add_edge("explain_and_verify", "log_to_observatory")
        builder.add_edge("log_to_observatory", END)
        return builder.compile()

    @staticmethod
    def _route_by_intent(state: AtlasGraphState) -> str:
        parsed = state["parsed_query"]
        return str(parsed.intent)

    def _resolve_cube_path(self, requested: str | Path | None) -> Path | None:
        if requested is not None and str(requested).strip():
            return Path(str(requested).strip())
        if self.default_cube_path is not None:
            return self.default_cube_path
        return None

    def _load_active_sources(self) -> list[DataSourceConfig]:
        if self.store is not None:
            try:
                return self.store.list_sources(include_archived=False)
            except Exception:
                pass
        return _load_yaml_data_sources(self.data_sources_path)

    @staticmethod
    def _resolve_cube_issuance_date(
        cube_path: Path,
        requested: date | None,
    ) -> date:
        with open_cube_zarr_v3(cube_path) as ds:
            times = pd.DatetimeIndex(ds.coords["time"].values)
        if len(times) == 0:
            raise ValueError(f"Cube {cube_path} has no timestamps")
        if requested is None:
            return times[-1].date()
        req_ts = pd.Timestamp(requested)
        eligible = times[times <= req_ts]
        if len(eligible) == 0:
            raise ValueError(
                f"Requested issuance_date {requested.isoformat()} precedes cube start "
                f"{times[0].date().isoformat()}"
            )
        return eligible[-1].date()

    def _run_preflight(
        self,
        *,
        cube_path: Path | None,
        requested_issuance_date: date | None,
        subregions: Sequence[str],
        intent: str,
        lead_months: int,
        include_gnn: bool,
    ) -> tuple[date, list[str], list[dict[str, Any]], dict[str, Any]]:
        sources = self._load_active_sources()
        execution_plan: list[str] = []
        qc_summary: dict[str, Any] = {"flagged_units": [], "mean_quality_score": 1.0}

        if cube_path is not None and cube_path.exists():
            resolved_dt = self._resolve_cube_issuance_date(cube_path, requested_issuance_date)
        else:
            resolved_dt = requested_issuance_date or date.today()

        active_vars, pre_launch_vars = resolve_source_availability(resolved_dt, sources)
        active_sources = [
            {
                "source_id": s.source_id,
                "name": s.name,
                "provider": s.provider,
                "variables": list(s.variables),
                "requires_spatial_aggregation": s.requires_spatial_aggregation,
                "archive_start_date": s.archive_start_date.isoformat(),
            }
            for s in sources
            if s.enabled
            and not s.archived
            and s.archive_start_date <= resolved_dt
            and (s.archive_end_date is None or resolved_dt <= s.archive_end_date)
        ]

        execution_plan.append(
            f"Symbolic preflight anchored at issuance_date={resolved_dt.isoformat()} "
            f"(strict temporal isolation t <= {resolved_dt.isoformat()})"
        )
        if pre_launch_vars:
            execution_plan.append(
                "Pre-launch modality masking active for variables: "
                + ", ".join(sorted(pre_launch_vars))
            )

        if cube_path is not None and cube_path.exists():
            with open_cube_zarr_v3(cube_path) as raw:
                ds_hist = raw.sel(time=slice(None, pd.Timestamp(resolved_dt))).load()
            units = _extract_spatial_units(ds_hist)
            target_units = [u for u in units if u.subregion in set(subregions)] or units
            qc_neuron = SensorQCNeuron(random_state=self.seed)
            qc_out = qc_neuron.run(
                NeuronInput(
                    request_id=f"atlas_qc_{uuid.uuid4().hex[:8]}",
                    spatial_units=units,
                    issuance_date=resolved_dt,
                    target_date=_add_months(resolved_dt, lead_months),
                    lead_months=lead_months,
                    cube_path=str(cube_path),
                )
            )
            scores = dict(qc_out.quality_score_by_unit)
            target_uids = {u.unit_id for u in target_units}
            target_scores = [scores[uid] for uid in target_uids if uid in scores]
            target_flagged = [uid for uid in qc_out.flagged_units if uid in target_uids]
            mean_q = sum(target_scores) / len(target_scores) if target_scores else 1.0
            qc_summary = {
                "quality_score_by_unit": scores,
                "flagged_units": list(qc_out.flagged_units),
                "mean_quality_score": round(mean_q, 4),
            }
            execution_plan.append(
                f"SensorQCNeuron verified {len(target_units)} elevation band(s) "
                f"(mean_qc={mean_q:.3f}, flagged={len(target_flagged)})"
            )

            # Check cloud occlusion at issuance_date strictly from ds_hist
            issue_slice = ds_hist.sel(time=pd.Timestamp(resolved_dt))
            if "cloud_fraction" in issue_slice.data_vars:
                t_uids = [u.unit_id for u in target_units]
                cf_vals = (
                    issue_slice["cloud_fraction"].sel(unit_id=t_uids).to_numpy().astype(np.float64)
                )
                occluded = [
                    uid for uid, cf in zip(t_uids, cf_vals, strict=True)
                    if math.isfinite(float(cf)) and float(cf) > 0.8
                ]
                if occluded:
                    execution_plan.append(
                        f"High cloud occlusion (cloud_fraction > 0.8) detected on "
                        f"{len(occluded)} unit(s): optical NDSI down-weighted in favor of SAR/ERA5"
                    )

        if intent == "seasonal_forecast":
            pathways = list(SIX_PHYSICS_EXPERTS if include_gnn else FIVE_PATHWAY_EXPERTS)
            execution_plan.append(
                f"Active forecast pathways ({len(pathways)}): {', '.join(pathways)} "
                "+ split conformal calibration + ontology guardrails"
            )
        elif intent == "field_vs_cube_comparison":
            execution_plan.append(
                "Field-vs-cube spatial support matching: aggregating point station readings "
                "to monthly elevation-band support via check_spatial_support_compatibility"
            )
        elif intent == "causal_driver_analysis":
            execution_plan.append(
                "Ontology-constrained PCMCI+ causal driver discovery strictly on t <= issuance_date"
            )
        else:
            execution_plan.append("Querying AI Observatory live telemetry, sources, and scoreboard")

        _ = active_vars
        return resolved_dt, execution_plan, active_sources, qc_summary

    def _fit_and_predict_experts(
        self,
        *,
        ds_hist: xr.Dataset,
        fit_end_date: date,
        predict_dates: Sequence[date],
        expert_names: Sequence[str],
        target_variable: TargetVariable,
        lead_months: int,
        unit_ids: Sequence[str],
        data_sources: Sequence[DataSourceConfig],
        gnn_already_leased: bool = False,
    ) -> dict[date, dict[str, dict[str, ExpertForecast]]]:
        """Fit requested experts strictly on ``t <= fit_end_date`` and predict ``predict_dates``."""
        ds_fit = ds_hist.sel(time=slice(None, pd.Timestamp(fit_end_date)))
        results: dict[date, dict[str, dict[str, ExpertForecast]]] = {dt: {} for dt in predict_dates}

        cpu_experts = [e for e in expert_names if e != "physics_gnn"]
        has_gnn = "physics_gnn" in expert_names

        for exp_name in cpu_experts:
            expert: BaseExpert = create_expert(exp_name, seed=self.seed)
            expert.fit(
                ds_fit,
                target_var=target_variable,
                lead_months=lead_months,
                fit_end_date=fit_end_date,
                kg=self.kg,
                data_sources=data_sources,
            )
            for dt in predict_dates:
                ds_ctx = ds_hist.sel(time=slice(None, pd.Timestamp(dt)))
                fcs = expert.predict(
                    ds_ctx,
                    issuance_date=dt,
                    lead_months=lead_months,
                    unit_ids=list(unit_ids),
                    kg=self.kg,
                    data_sources=data_sources,
                )
                results[dt][exp_name] = {fc.unit_id: fc for fc in fcs}

        if has_gnn:
            def _run_gnn() -> None:
                gnn = create_expert(
                    "physics_gnn",
                    epochs=self.gnn_epochs,
                    prefer_gpu=True,
                    max_vram_gb=4.0,
                    seed=self.seed,
                )
                gnn.fit(
                    ds_fit,
                    target_var=target_variable,
                    lead_months=lead_months,
                    fit_end_date=fit_end_date,
                    kg=self.kg,
                    data_sources=data_sources,
                )
                for dt in predict_dates:
                    ds_ctx = ds_hist.sel(time=slice(None, pd.Timestamp(dt)))
                    fcs = gnn.predict(
                        ds_ctx,
                        issuance_date=dt,
                        lead_months=lead_months,
                        unit_ids=list(unit_ids),
                        kg=self.kg,
                        data_sources=data_sources,
                    )
                    results[dt]["physics_gnn"] = {fc.unit_id: fc for fc in fcs}

            if gnn_already_leased:
                _run_gnn()
            else:
                with self.vram.gpu_lease("pytorch", model_name="physics_gnn"):
                    _run_gnn()

        return results

    def _run_calibrated_forecast_core(
        self,
        *,
        cube_path: Path,
        subregions: Sequence[str],
        target_variable: TargetVariable,
        lead_months: int,
        resolved_issuance_date: date,
        include_gnn: bool,
        data_sources: Sequence[DataSourceConfig],
        qc_summary: dict[str, Any],
    ) -> tuple[MetaExperimentId, list[dict[str, Any]]]:
        """Leak-free Phase 3->5 expert fit, meta-combination, conformal calibration, and guardrails.

        Slices ``ds_hist = open_cube_zarr_v3(cube_path).sel(time=slice(None, resolved_issuance))``
        immediately so future timestamps strictly ``> resolved_issuance_date`` never enter RAM.
        """
        if not cube_path.exists():
            raise FileNotFoundError(f"Zarr v3 cube not found: {cube_path}")

        with open_cube_zarr_v3(cube_path) as raw:
            ds_hist = raw.sel(time=slice(None, pd.Timestamp(resolved_issuance_date))).load()

        times = pd.DatetimeIndex(ds_hist.coords["time"].values)
        if len(times) < lead_months + 12:
            raise ValueError(
                f"Insufficient historical timestamps ({len(times)}) in cube before "
                f"{resolved_issuance_date.isoformat()}"
            )

        all_unit_ids = [str(u) for u in ds_hist.coords["unit_id"].values]
        unit_meta = BaseExpert._extract_unit_metadata(ds_hist)
        norm_subs = set(normalize_subregions(list(subregions)))
        selected_unit_ids = [
            uid for uid in all_unit_ids if unit_meta[uid]["subregion"] in norm_subs
        ] or all_unit_ids

        expert_names: tuple[str, ...] = (
            SIX_PHYSICS_EXPERTS if include_gnn else FIVE_PATHWAY_EXPERTS
        )
        experiment_id: MetaExperimentId = "E09" if include_gnn else "E08"
        phys_var = TARGET_TO_PHYSICAL[target_variable]

        # Build strictly historical verified calibration window inside ds_hist:
        # every calibration target_date <= resolved_issuance_date, and cal_fit_end < cal_issue.
        n_times = len(times)
        max_cal = min(self.calibration_months, max(6, n_times - lead_months - 24))
        cal_target_indices = list(range(max(24 + lead_months, n_times - max_cal), n_times))
        cal_pairs = [
            (t_idx - lead_months, t_idx)
            for t_idx in cal_target_indices
            if t_idx - lead_months >= 24
        ]

        qc_scores: dict[str, float] = dict(qc_summary.get("quality_score_by_unit") or {})
        qc_flagged: set[str] = set(qc_summary.get("flagged_units") or [])

        # Wrap all GNN compute in one clean PyTorch VRAM lease so lifecycle is ollama->pytorch->ollama
        def _execute_pipeline(gnn_leased: bool) -> list[dict[str, Any]]:
            cal_rows: list[dict[str, Any]] = []
            if len(cal_pairs) >= 6:
                cal_fit_end_idx = cal_pairs[0][0] - 1
                cal_fit_end_dt = times[cal_fit_end_idx].date()
                cal_issue_dates = [times[i_idx].date() for i_idx, _ in cal_pairs]
                cal_preds = self._fit_and_predict_experts(
                    ds_hist=ds_hist,
                    fit_end_date=cal_fit_end_dt,
                    predict_dates=cal_issue_dates,
                    expert_names=expert_names,
                    target_variable=target_variable,
                    lead_months=lead_months,
                    unit_ids=all_unit_ids,
                    data_sources=data_sources,
                    gnn_already_leased=gnn_leased,
                )
                ds_cal_fit = ds_hist.sel(time=slice(None, pd.Timestamp(cal_fit_end_dt)))
                cal_clim_mu, cal_clim_sd = BaseExpert._fit_monthly_climatology(
                    ds_cal_fit, phys_var, all_unit_ids
                )
                for i_idx, t_idx in cal_pairs:
                    i_dt = times[i_idx].date()
                    t_dt = times[t_idx].date()
                    _, pre_vars = resolve_source_availability(i_dt, data_sources)
                    obs_raw = (
                        ds_hist.isel(time=t_idx)[phys_var]
                        .sel(unit_id=all_unit_ids)
                        .to_numpy()
                        .astype(np.float64)
                    )
                    cal_rows.extend(
                        _build_feature_row(
                            ds_slice=ds_hist.isel(time=i_idx),
                            unit_ids=all_unit_ids,
                            unit_meta=unit_meta,
                            issue_dt=i_dt,
                            target_dt=t_dt,
                            lead_months=lead_months,
                            target_variable=target_variable,
                            expert_names=expert_names,
                            preds_by_expert=cal_preds[i_dt],
                            pre_launch_vars=pre_vars,
                            qc_scores=qc_scores,
                            qc_flagged=qc_flagged,
                            clim_mean=cal_clim_mu,
                            clim_std=cal_clim_sd,
                            obs_raw_arr=obs_raw,
                        )
                    )

            # Fit final experts on full ds_hist (t <= resolved_issuance_date) and predict target
            final_preds = self._fit_and_predict_experts(
                ds_hist=ds_hist,
                fit_end_date=resolved_issuance_date,
                predict_dates=[resolved_issuance_date],
                expert_names=expert_names,
                target_variable=target_variable,
                lead_months=lead_months,
                unit_ids=all_unit_ids,
                data_sources=data_sources,
                gnn_already_leased=gnn_leased,
            )[resolved_issuance_date]

            full_clim_mu, full_clim_sd = BaseExpert._fit_monthly_climatology(
                ds_hist, phys_var, all_unit_ids
            )
            target_dt = _add_months(resolved_issuance_date, lead_months)
            _, issue_pre_vars = resolve_source_availability(resolved_issuance_date, data_sources)
            live_rows = _build_feature_row(
                ds_slice=ds_hist.sel(time=pd.Timestamp(resolved_issuance_date)),
                unit_ids=all_unit_ids,
                unit_meta=unit_meta,
                issue_dt=resolved_issuance_date,
                target_dt=target_dt,
                lead_months=lead_months,
                target_variable=target_variable,
                expert_names=expert_names,
                preds_by_expert=final_preds,
                pre_launch_vars=issue_pre_vars,
                qc_scores=qc_scores,
                qc_flagged=qc_flagged,
                clim_mean=full_clim_mu,
                clim_std=full_clim_sd,
                obs_raw_arr=None,
            )

            cal_df = pd.DataFrame(cal_rows)
            live_df = pd.DataFrame(live_rows)

            if not cal_df.empty:
                combined_hist_live = pd.concat([cal_df, live_df], ignore_index=True)
                combined_hist_live = add_rolling_past_expert_errors(
                    combined_hist_live, expert_names, window_months=24
                )
                cal_df = combined_hist_live.iloc[: len(cal_df)].reset_index(drop=True)
                live_df = combined_hist_live.iloc[len(cal_df) :].reset_index(drop=True)

            # Fit meta-combiner & split conformal calibrator strictly on verified historical OOF
            combiner: BaseMetaCombiner
            calibrator = AdaptiveSplitConformalCalibrator(min_subgroup_samples=12)

            if not cal_df.empty and len(pd.to_datetime(cal_df["issuance_date"]).unique()) >= 6:
                uniq_cal = np.sort(pd.to_datetime(cal_df["issuance_date"]).unique())
                split_idx = max(3, int(round(len(uniq_cal) * 0.65)))
                split_cutoff = uniq_cal[min(split_idx, len(uniq_cal) - 2)]
                fit_df = cal_df[pd.to_datetime(cal_df["issuance_date"]) < split_cutoff].copy()
                conf_df = cal_df[pd.to_datetime(cal_df["issuance_date"]) >= split_cutoff].copy()

                try:
                    if include_gnn:
                        combiner = PhysicsConstrainedDynamicCombiner(
                            expert_names,
                            tau_grid=(0.35, 0.75, 1.5),
                            shrink_grid=(0.25, 0.50),
                            lambda_phys_grid=(0.25, 0.5, 1.0),
                            seed=self.seed,
                        ).fit(fit_df)
                    else:
                        combiner = FFORMAContextualCombiner(
                            expert_names,
                            tau_grid=(0.35, 0.75, 1.5),
                            shrink_grid=(0.25, 0.50),
                            seed=self.seed,
                        ).fit(fit_df)
                except Exception:
                    combiner = RegularizedStackingCombiner(expert_names, seed=self.seed).fit(fit_df)

                conf_preds = combiner.predict_weights_and_combined(conf_df)
                calibrator.fit(conf_preds)

                # Refit combiner on full historical OOF window (still <= resolved_issuance_date)
                try:
                    combiner.fit(cal_df)
                except Exception:
                    combiner = RegularizedStackingCombiner(expert_names, seed=self.seed).fit(cal_df)
            else:
                combiner = EqualWeightCombiner(expert_names, seed=self.seed).fit(live_df)
                calibrator.fit(pd.DataFrame(columns=["obs_target_anomaly", "combined_pred", "ensemble_std"]))

            live_selected = live_df[live_df["unit_id"].isin(selected_unit_ids)].reset_index(
                drop=True
            )
            meta_df = combiner.predict_weights_and_combined(live_selected)
            cal_out = calibrator.calibrate(meta_df)
            guarded = apply_physical_guardrails(cal_out, self.kg, clamp_to_valid_range=True)

            output_records: list[dict[str, Any]] = []
            for idx in range(len(guarded)):
                row = guarded.iloc[idx]
                uid = str(row["unit_id"])
                weights_dict = {
                    exp: round(float(row[f"weight_{exp}"]), 6) for exp in expert_names
                }
                # Re-normalize tiny rounding residual onto max weight so sum == 1.0 exactly
                w_sum = sum(weights_dict.values())
                if w_sum > 0.0 and abs(w_sum - 1.0) > 1e-12:
                    top_k = max(weights_dict, key=lambda k: weights_dict[k])
                    weights_dict[top_k] = round(weights_dict[top_k] + (1.0 - w_sum), 6)

                exp_preds = {
                    exp: round(float(row[f"pred_{exp}"]), 6) for exp in expert_names
                }
                output_records.append(
                    {
                        "experiment_id": experiment_id,
                        "unit_id": uid,
                        "subregion": str(row["subregion"]),
                        "season": str(row["season"]),
                        "issuance_date": resolved_issuance_date.isoformat(),
                        "target_date": target_dt.isoformat(),
                        "lead_months": int(lead_months),
                        "target_variable": target_variable,
                        "combined_pred": round(float(row["combined_pred"]), 6),
                        "raw_combined_pred": round(float(row["raw_combined_pred"]), 6),
                        "ensemble_std": round(float(row["ensemble_std"]), 6),
                        "calibrated_std": round(float(row["calibrated_std"]), 6),
                        "lower_80": round(float(row["lower_80"]), 6),
                        "upper_80": round(float(row["upper_80"]), 6),
                        "lower_90": round(float(row["lower_90"]), 6),
                        "upper_90": round(float(row["upper_90"]), 6),
                        "expert_weights": weights_dict,
                        "expert_predictions": exp_preds,
                        "physics_flags": list(row["physics_flags"]),
                        "guardrail_clamped": bool(row["guardrail_clamped"]),
                    }
                )
            return output_records

        if include_gnn:
            with self.vram.gpu_lease("pytorch", model_name="physics_gnn"):
                forecasts = _execute_pipeline(gnn_leased=True)
        else:
            forecasts = _execute_pipeline(gnn_leased=False)

        return experiment_id, forecasts

    # ------------------------------------------------------------------
    # LangGraph Nodes
    # ------------------------------------------------------------------

    def _parse_query_node(self, state: AtlasGraphState) -> dict[str, Any]:
        question = state["question"]
        req_dt = state.get("requested_issuance_date")
        with self.vram.gpu_lease("ollama", model_name=self.ollama.model):
            parsed, mode = self.ollama.parse_query(question, default_issuance_date=req_dt)
        if req_dt is not None and parsed.issuance_date is None:
            parsed = parsed.model_copy(update={"issuance_date": req_dt})
        return {"parsed_query": parsed, "llm_mode": mode}

    def _symbolic_preflight_node(self, state: AtlasGraphState) -> dict[str, Any]:
        parsed = state["parsed_query"]
        cube_path = self._resolve_cube_path(state.get("cube_path"))
        req_dt = state.get("requested_issuance_date") or parsed.issuance_date
        resolved_dt, plan, sources_used, qc_summary = self._run_preflight(
            cube_path=cube_path,
            requested_issuance_date=req_dt,
            subregions=parsed.subregions,
            intent=parsed.intent,
            lead_months=parsed.lead_months,
            include_gnn=bool(state.get("include_gnn", True)),
        )
        return {
            "resolved_issuance_date": resolved_dt,
            "execution_plan": plan,
            "data_sources_used": sources_used,
            "qc_summary": qc_summary,
        }

    def _execute_forecast_node(self, state: AtlasGraphState) -> dict[str, Any]:
        parsed = state["parsed_query"]
        cube_path = self._resolve_cube_path(state.get("cube_path"))
        if cube_path is None or not cube_path.exists():
            plan = list(state.get("execution_plan") or [])
            plan.append("Skipped numerical forecast: local Zarr v3 climate cube unavailable")
            return {
                "experiment_id": "E09" if state.get("include_gnn", True) else "E08",
                "forecasts": [],
                "execution_plan": plan,
            }

        data_sources = self._load_active_sources()
        exp_id, forecasts = self._run_calibrated_forecast_core(
            cube_path=cube_path,
            subregions=parsed.subregions,
            target_variable=parsed.target_variable,
            lead_months=parsed.lead_months,
            resolved_issuance_date=state["resolved_issuance_date"],
            include_gnn=bool(state.get("include_gnn", True)),
            data_sources=data_sources,
            qc_summary=state.get("qc_summary") or {},
        )
        return {
            "experiment_id": exp_id,
            "forecasts": forecasts,
        }

    def _resolve_field_dataset_for_query(
        self,
        parsed: ParsedAtlasQuery,
    ) -> tuple[FieldDatasetRecord | None, str | None]:
        if self.store is None:
            return None, None
        if parsed.field_dataset_id:
            try:
                ds = self.store.get_field_dataset(parsed.field_dataset_id)
                return ds, parsed.station_id
            except KeyError:
                pass

        datasets = self.store.list_field_datasets(include_archived=False)
        if not datasets:
            return None, None

        target_station = (parsed.station_id or "").strip().lower()
        target_subs = {s.lower() for s in parsed.subregions}
        target_param = parsed.parameter

        def _score(d: FieldDatasetRecord) -> tuple[int, int, int, int]:
            st_match = 1 if (
                target_station
                and any(target_station in st.lower() for st in d.stations)
            ) else 0
            sub_match = 1 if (
                (d.subregion_hint and d.subregion_hint.lower() in target_subs)
                or any(s.lower() in st.lower() for s in target_subs for st in d.stations)
            ) else 0
            param_match = 1 if (target_param and target_param in d.parameters) else 0
            val_pref = 1 if d.purpose == "validation" else 0
            return (st_match, param_match, sub_match, val_pref)

        best = max(datasets, key=_score)
        matched_station: str | None = parsed.station_id
        if target_station:
            for st in best.stations:
                if target_station in st.lower():
                    matched_station = st
                    break
        elif len(best.stations) == 1:
            matched_station = best.stations[0]
        return best, matched_station

    def _execute_field_comparison_node(self, state: AtlasGraphState) -> dict[str, Any]:
        parsed = state["parsed_query"]
        cube_path = self._resolve_cube_path(state.get("cube_path"))
        plan = list(state.get("execution_plan") or [])
        sources_used = list(state.get("data_sources_used") or [])

        if self.store is None or cube_path is None or not cube_path.exists():
            plan.append("Field comparison unavailable: ObservatoryStore or Zarr cube missing")
            return {"comparison_result": None, "execution_plan": plan}

        dataset, matched_station = self._resolve_field_dataset_for_query(parsed)
        if dataset is None:
            plan.append("No persisted physical/field observation datasets found in ObservatoryStore")
            return {"comparison_result": None, "execution_plan": plan}

        subregion_arg = (
            parsed.subregions[0]
            if len(parsed.subregions) == 1
            else dataset.subregion_hint
        )
        comp = compare_field_against_cube(
            self.store,
            cube_path,
            dataset_id=dataset.dataset_id,
            station_id=matched_station,
            parameter=parsed.parameter,
            subregion=subregion_arg,
            cutoff_utc=None,
            aggregated_to_target=True,
        )
        comp_dict = comp.model_dump(mode="json")
        comp_dict["dataset_purpose"] = dataset.purpose
        comp_dict["dataset_name"] = dataset.name
        sources_used.append(
            {
                "source_id": dataset.linked_source_id or dataset.dataset_id,
                "name": dataset.name,
                "provider": "field_observation",
                "purpose": dataset.purpose,
                "variables": list(dataset.parameters),
                "requires_spatial_aggregation": True,
            }
        )
        plan.append(
            f"Compared field dataset '{dataset.name}' (purpose={dataset.purpose}) "
            f"against {comp.matched_unit_id} ({comp.n_paired_months} paired month(s))"
        )
        return {
            "comparison_result": comp_dict,
            "execution_plan": plan,
            "data_sources_used": sources_used,
        }

    def _execute_causal_analysis_node(self, state: AtlasGraphState) -> dict[str, Any]:
        parsed = state["parsed_query"]
        cube_path = self._resolve_cube_path(state.get("cube_path"))
        resolved_dt = state["resolved_issuance_date"]
        phys_target = TARGET_TO_PHYSICAL[parsed.target_variable]
        drivers: list[dict[str, Any]] = []

        # 1. Run regime-aware PCMCI+ strictly on t <= resolved_issuance_date when cube is available
        if cube_path is not None and cube_path.exists():
            with open_cube_zarr_v3(cube_path) as raw:
                ds_hist = raw.sel(time=slice(None, pd.Timestamp(resolved_dt))).load()
            if ds_hist.sizes.get("time", 0) >= 36:
                artifact = run_regime_causal_discovery(
                    ds_hist,
                    self.kg,
                    train_end_date=resolved_dt,
                    target_vars=(phys_target,),
                    tau_max=3,
                    pc_alpha=0.10,
                    alpha_level=0.10,
                )
                req_subs = set(parsed.subregions)
                active_season = month_to_season(resolved_dt.month)
                for regime in artifact.regimes:
                    if regime.subregion not in req_subs:
                        continue
                    for edge in regime.edges:
                        if edge.target != phys_target:
                            continue
                        onto = self.kg.get_edge(edge.source, edge.target)
                        drivers.append(
                            {
                                "subregion": regime.subregion,
                                "season": regime.season,
                                "active_season_match": regime.season == active_season,
                                "source": edge.source,
                                "target": edge.target,
                                "lag_months": edge.lag_months,
                                "effect_strength": round(float(edge.effect_strength), 4),
                                "p_value": round(float(edge.p_value), 6),
                                "sign": edge.sign,
                                "expected_sign": edge.expected_ontology_sign,
                                "sign_consistent_with_ontology": edge.sign_consistent_with_ontology,
                                "equation_id": onto.equation_id if onto else None,
                                "citation": onto.citation if onto else None,
                                "origin": "pcmci_plus",
                            }
                        )
                drivers.sort(
                    key=lambda d: (
                        not bool(d.get("active_season_match")),
                        -abs(float(d.get("effect_strength") or 0.0)),
                    )
                )

        # 2. Supplement with symbolic ontology edges targeting phys_target (and 2-hop drivers)
        seen_pairs = {(str(d["source"]), str(d["target"])) for d in drivers}
        for edge in self.kg.config.edges:
            if edge.target == phys_target and (edge.source, edge.target) not in seen_pairs:
                drivers.append(
                    {
                        "subregion": ", ".join(parsed.subregions),
                        "season": month_to_season(resolved_dt.month),
                        "source": edge.source,
                        "target": edge.target,
                        "lag_months": edge.allowed_lags_months[0],
                        "allowed_lags_months": list(edge.allowed_lags_months),
                        "effect_strength": None,
                        "p_value": None,
                        "sign": edge.expected_sign,
                        "expected_sign": edge.expected_sign,
                        "sign_consistent_with_ontology": True,
                        "equation_id": edge.equation_id,
                        "citation": edge.citation,
                        "origin": "physical_ontology",
                    }
                )
        return {"causal_drivers": drivers[:12]}

    def _execute_observatory_status_node(self, state: AtlasGraphState) -> dict[str, Any]:
        cube_path = self._resolve_cube_path(state.get("cube_path"))
        if self.store is None:
            return {
                "observatory_status": {
                    "store_attached": False,
                    "source_count": len(self._load_active_sources()),
                    "field_dataset_count": 0,
                    "retrain_run_count": 0,
                    "verified_predictions": 0,
                    "pending_predictions": 0,
                    "vram": self.vram.status(),
                }
            }

        sources = self.store.list_sources_with_coverage(
            cube_path=cube_path if cube_path and cube_path.exists() else None
        )
        field_ds = self.store.list_field_datasets(include_archived=False)
        retrain_runs = self.store.list_retrain_runs(limit=10)
        acc = self.store.get_accuracy_summary()
        return {
            "observatory_status": {
                "store_attached": True,
                "source_count": len(sources),
                "fresh_sources": sum(1 for s in sources if s.freshness_status == "fresh"),
                "field_dataset_count": len(field_ds),
                "field_datasets_by_purpose": {
                    p: sum(1 for d in field_ds if d.purpose == p)
                    for p in ("training", "calibration", "validation", "analysis_only")
                },
                "retrain_run_count": len(retrain_runs),
                "verified_predictions": acc.verified_count,
                "pending_predictions": acc.pending_count,
                "overall_rmse": acc.rmse,
                "overall_mae": acc.mae,
                "empirical_coverage": acc.empirical_coverage,
                "vram": self.vram.status(),
            }
        }

    def _retrieve_literature_node(self, state: AtlasGraphState) -> dict[str, Any]:
        parsed = state["parsed_query"]
        terms: list[str] = [
            parsed.raw_question,
            parsed.target_variable.replace("_", " "),
            " ".join(parsed.subregions),
        ]
        forecasts = state.get("forecasts") or []
        if forecasts:
            weights = forecasts[0].get("expert_weights") or {}
            top_exps = sorted(weights.items(), key=lambda kv: float(kv[1]), reverse=True)[:2]
            terms.extend(name for name, _ in top_exps)
            for f in forecasts:
                for flag in f.get("physics_flags") or []:
                    terms.append(str(flag))
        comp = state.get("comparison_result")
        if comp:
            terms.append(str(comp.get("parameter") or ""))
            terms.append("spatial support elevation band point AWS")
        for drv in (state.get("causal_drivers") or [])[:3]:
            terms.append(f"{drv.get('source')} {drv.get('target')}")

        hits = self.rag.retrieve(" ".join(t for t in terms if t), top_k=4)
        return {"citations": [h.model_dump(mode="json") for h in hits]}

    def _explain_and_verify_node(self, state: AtlasGraphState) -> dict[str, Any]:
        parsed = state["parsed_query"]
        forecasts = list(state.get("forecasts") or [])
        comparison = state.get("comparison_result")
        drivers = list(state.get("causal_drivers") or [])
        citations = list(state.get("citations") or [])
        obs_status = state.get("observatory_status")

        context: dict[str, Any] = {
            "parsed_query": parsed.model_dump(mode="json"),
            "execution_plan": list(state.get("execution_plan") or []),
            "forecasts": forecasts,
            "comparison_result": comparison,
            "causal_drivers": drivers[:6],
            "observatory_status": obs_status,
            "citations": [
                {
                    "doc_id": c.get("doc_id"),
                    "title": c.get("title"),
                    "equation_id": c.get("equation_id"),
                    "citation": c.get("citation"),
                }
                for c in citations
            ],
        }

        with self.vram.gpu_lease("ollama", model_name=self.ollama.model):
            explanation, synth_mode = self.ollama.synthesize_explanation(context)

        verified = verify_explanation_grounding(
            explanation,
            forecasts=forecasts,
            comparison_result=comparison,
            causal_drivers=drivers,
        )
        llm_mode: LLMMode = (
            "ollama"
            if (state.get("llm_mode") == "ollama" and synth_mode == "ollama")
            else "deterministic_fallback"
        )
        return {
            "scientific_explanation": explanation,
            "grounding_verified": verified,
            "llm_mode": llm_mode,
        }

    def _log_to_observatory_node(self, state: AtlasGraphState) -> dict[str, Any]:
        if not state.get("log_to_observatory", True) or self.store is None:
            return {"logged_prediction_ids": []}

        parsed = state["parsed_query"]
        forecasts = list(state.get("forecasts") or [])
        exp_id = str(state.get("experiment_id") or "E09")
        model_version = f"atlas_{exp_id}"
        query_id = state["query_id"]
        latency_ms = round((time.perf_counter() - state["t0_perf"]) * 1000.0, 2)

        pred_creates: list[PredictionCreate] = []
        agg_weights: dict[str, list[float]] = {}
        activated_experts: set[str] = set()

        for row in forecasts:
            w_map = {str(k): float(v) for k, v in (row.get("expert_weights") or {}).items()}
            p_map = {str(k): float(v) for k, v in (row.get("expert_predictions") or {}).items()}
            for exp_name, w_val in w_map.items():
                agg_weights.setdefault(exp_name, []).append(w_val)
                if w_val > 0.0:
                    activated_experts.add(exp_name)
            pred_creates.append(
                PredictionCreate(
                    query_id=query_id,
                    model_version=model_version,
                    issuance_date=date.fromisoformat(str(row["issuance_date"])),
                    target_date=date.fromisoformat(str(row["target_date"])),
                    lead_months=int(row["lead_months"]),
                    unit_id=str(row["unit_id"]),
                    subregion=str(row["subregion"]),
                    target_variable=str(row["target_variable"]),
                    combined_pred=float(row["combined_pred"]),
                    lower_bound=float(row["lower_90"]),
                    upper_bound=float(row["upper_90"]),
                    expert_weights=w_map,
                    expert_predictions=p_map,
                )
            )

        mean_weights = {
            k: round(sum(vals) / len(vals), 6) for k, vals in sorted(agg_weights.items())
        }
        audit_payload = QueryAuditCreate(
            query_id=query_id,
            question_text=state["question"],
            parsed_intent=parsed.model_dump(mode="json"),
            data_sources_used=list(state.get("data_sources_used") or []),
            model_version=model_version,
            activated_experts=sorted(activated_experts),
            expert_weights=mean_weights,
            summary_answer=str(state.get("scientific_explanation") or ""),
            latency_ms=max(0.0, latency_ms),
            predictions=pred_creates,
            verification_summary={
                "intent": parsed.intent,
                "grounding_verified": bool(state.get("grounding_verified", False)),
                "llm_mode": str(state.get("llm_mode") or "deterministic_fallback"),
                "forecast_count": len(pred_creates),
            },
        )
        record = self.store.log_query(audit_payload)
        return {"logged_prediction_ids": list(record.prediction_ids)}

    # ------------------------------------------------------------------
    # Public Entrypoints
    # ------------------------------------------------------------------

    def run_headless_forecast(self, request: AtlasForecastRequest) -> AtlasForecastResponse:
        """Execute deterministic Phases 1–5 seasonal forecast without invoking any LLM."""
        t0 = time.perf_counter()
        vram_start = len(self.vram.lease_history)
        cube_path = self._resolve_cube_path(request.cube_path)
        if cube_path is None or not cube_path.exists():
            raise FileNotFoundError(
                f"Zarr v3 climate cube not found: {cube_path or '<unset>'}"
            )

        resolved_dt, plan, sources_used, qc_summary = self._run_preflight(
            cube_path=cube_path,
            requested_issuance_date=request.issuance_date,
            subregions=request.subregions,
            intent="seasonal_forecast",
            lead_months=request.lead_months,
            include_gnn=request.include_gnn,
        )
        data_sources = self._load_active_sources()
        exp_id, forecasts = self._run_calibrated_forecast_core(
            cube_path=cube_path,
            subregions=request.subregions,
            target_variable=request.target_variable,
            lead_months=request.lead_months,
            resolved_issuance_date=resolved_dt,
            include_gnn=request.include_gnn,
            data_sources=data_sources,
            qc_summary=qc_summary,
        )

        if request.log_to_observatory and self.store is not None and forecasts:
            model_version = f"atlas_{exp_id}"
            for row in forecasts:
                self.store.log_prediction(
                    PredictionCreate(
                        model_version=model_version,
                        issuance_date=resolved_dt,
                        target_date=date.fromisoformat(str(row["target_date"])),
                        lead_months=request.lead_months,
                        unit_id=str(row["unit_id"]),
                        subregion=str(row["subregion"]),
                        target_variable=request.target_variable,
                        combined_pred=float(row["combined_pred"]),
                        lower_bound=float(row["lower_90"]),
                        upper_bound=float(row["upper_90"]),
                        expert_weights=dict(row["expert_weights"]),
                        expert_predictions=dict(row["expert_predictions"]),
                    )
                )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        vram_events = self.vram.lease_history[vram_start:]
        return AtlasForecastResponse(
            issuance_date=resolved_dt,
            target_date=_add_months(resolved_dt, request.lead_months),
            target_variable=request.target_variable,
            lead_months=request.lead_months,
            experiment_id=exp_id,
            execution_plan=plan,
            data_sources_used=sources_used,
            forecasts=forecasts,
            vram_events=vram_events,
            latency_ms=latency_ms,
        )

    def ask(self, request: AtlasAskRequest) -> AtlasAskResponse:
        """Run the full compiled LangGraph workflow for a natural-language scientific query."""
        t0 = time.perf_counter()
        vram_start = len(self.vram.lease_history)
        query_id = f"q_{uuid.uuid4().hex[:12]}"

        initial_state: AtlasGraphState = {
            "query_id": query_id,
            "question": request.question,
            "cube_path": request.cube_path,
            "requested_issuance_date": request.issuance_date,
            "include_gnn": request.include_gnn,
            "log_to_observatory": request.log_to_observatory,
            "t0_perf": t0,
            "vram_start_idx": vram_start,
            "forecasts": [],
            "comparison_result": None,
            "causal_drivers": [],
            "citations": [],
            "observatory_status": None,
        }
        final_state: AtlasGraphState = self._graph.invoke(initial_state)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        vram_events = self.vram.lease_history[vram_start:]

        return AtlasAskResponse(
            query_id=query_id,
            parsed_query=final_state["parsed_query"],
            execution_plan=list(final_state.get("execution_plan") or []),
            data_sources_used=list(final_state.get("data_sources_used") or []),
            forecasts=list(final_state.get("forecasts") or []),
            comparison_result=final_state.get("comparison_result"),
            causal_drivers=list(final_state.get("causal_drivers") or []),
            citations=list(final_state.get("citations") or []),
            scientific_explanation=str(final_state.get("scientific_explanation") or ""),
            grounding_verified=bool(final_state.get("grounding_verified", False)),
            llm_mode=final_state.get("llm_mode", "deterministic_fallback"),
            vram_events=vram_events,
            latency_ms=latency_ms,
        )


__all__ = ["AtlasGraphState", "AtlasOrchestrator"]

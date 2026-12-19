"""Strict Pydantic v2 schemas for GeoHarvest AI Observatory operations."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from geoharvest_ai.contracts.schemas import SpatialSupportType
from geoharvest_ai.data.field_ingest import InstrumentType, ObservationQCStatus

DataSourceProvider = Literal[
    "google_earth_engine",
    "copernicus_cds",
    "nasa_earthdata",
    "stac_api",
    "noaa_cpc",
    "local_aws",
    "local_zarr",
    "field_observation",
    "custom",
]

DatasetPurpose = Literal["training", "calibration", "validation", "analysis_only"]

FreshnessStatus = Literal["fresh", "stale", "missing", "downloading"]
DownloadVersionState = Literal[
    "queued",
    "downloading",
    "downloaded",
    "failed",
    "paused",
    "cancelled",
]
RetrainIntervalType = Literal["interval_days", "monthly_day", "cron"]
RetrainTrigger = Literal["scheduled", "manual"]
RetrainRunStatus = Literal[
    "queued",
    "downloading_data",
    "training",
    "evaluating",
    "promoted",
    "rejected",
    "failed",
]
VerificationStatus = Literal["pending", "verified"]


class DataSourceBase(BaseModel):
    """Shared validation fields for Observatory data source definitions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    provider: DataSourceProvider
    asset_id: str = Field(default="")
    variables: list[str] = Field(min_length=1)
    band_mapping: dict[str, str] = Field(default_factory=dict)
    spatial_resolution: str = Field(min_length=1)
    temporal_cadence: str = Field(min_length=1)
    archive_start_date: date
    archive_end_date: date | None = None
    latency_days: int = Field(default=0, ge=0)
    aoi_default: str = Field(default="Indus_Ladakh", min_length=1)
    enabled: bool = True
    requires_spatial_aggregation: bool = False
    extra_params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("variables")
    @classmethod
    def _validate_variables(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values if v.strip()]
        if not cleaned:
            raise ValueError("variables must contain at least one non-empty variable name")
        return list(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def _validate_provider_and_dates(self) -> DataSourceBase:
        if self.provider == "google_earth_engine" and not self.asset_id.strip():
            raise ValueError("google_earth_engine sources must define a non-empty asset_id")
        if not self.asset_id.strip():
            raise ValueError("asset_id must be non-empty")
        if self.archive_end_date is not None and self.archive_end_date < self.archive_start_date:
            raise ValueError(
                f"archive_end_date ({self.archive_end_date}) must be >= "
                f"archive_start_date ({self.archive_start_date})"
            )
        return self


class DataSourceCreate(DataSourceBase):
    """Payload to register a new Observatory data source."""

    source_id: str = Field(min_length=2, pattern=r"^[a-zA-Z0-9_-]+$")


class DataSourceUpdate(BaseModel):
    """Partial update payload for an existing Observatory data source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str | None = Field(default=None, min_length=1)
    provider: DataSourceProvider | None = None
    asset_id: str | None = None
    variables: list[str] | None = None
    band_mapping: dict[str, str] | None = None
    spatial_resolution: str | None = Field(default=None, min_length=1)
    temporal_cadence: str | None = Field(default=None, min_length=1)
    archive_start_date: date | None = None
    archive_end_date: date | None = None
    clear_archive_end_date: bool = False
    latency_days: int | None = Field(default=None, ge=0)
    aoi_default: str | None = Field(default=None, min_length=1)
    enabled: bool | None = None
    requires_spatial_aggregation: bool | None = None
    extra_params: dict[str, Any] | None = None


class DataSourceConfig(DataSourceBase):
    """Persisted Observatory data source configuration record."""

    source_id: str = Field(min_length=2, pattern=r"^[a-zA-Z0-9_-]+$")
    archived: bool = False
    created_at: datetime
    updated_at: datetime


class DownloadVersionSummary(BaseModel):
    """Normalized projection of a native GeoHarvest download job linked to the Observatory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_name: str = Field(min_length=1)
    dataset_version: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    asset_id: str = Field(min_length=1)
    date_start: str | None = None
    date_end: str | None = None
    status: DownloadVersionState
    native_status: str = Field(min_length=1)
    progress: float = Field(default=0.0, ge=0.0, le=100.0)
    destination: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    error: str | None = None
    aoi_id: str | None = None
    aoi_name: str | None = None
    bbox: list[float] | None = None


class DataSourceCoverageStatus(DataSourceConfig):
    """Data source metadata merged with live Zarr v3 coverage and native download status."""

    local_start_date: date | None = None
    local_end_date: date | None = None
    missing_fraction: float | None = Field(default=None, ge=0.0, le=1.0)
    latest_qc_score: float | None = Field(default=None, ge=0.0, le=1.0)
    freshness_status: FreshnessStatus = "missing"
    ontology_mapped_variables: list[str] = Field(default_factory=list)
    auxiliary_variables: list[str] = Field(default_factory=list)
    active_download_jobs: list[DownloadVersionSummary] = Field(default_factory=list)
    downloaded_versions: list[DownloadVersionSummary] = Field(default_factory=list)


class RetrainScheduleCreate(BaseModel):
    """Payload to create a recurring retraining schedule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schedule_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1)
    enabled: bool = True
    interval_type: RetrainIntervalType
    interval_value: str = Field(min_length=1)
    target_variables: list[Literal["snow_cover_anomaly", "lst_anomaly"]] = Field(
        default=["snow_cover_anomaly", "lst_anomaly"], min_length=1
    )
    lead_months: list[int] = Field(default_factory=lambda: [1, 2, 3], min_length=1)
    sync_sources_before_retrain: bool = False
    auto_promote_on_improvement: bool = True
    max_rmse_regression_pct: float = Field(default=0.0, ge=0.0, le=50.0)

    @field_validator("lead_months")
    @classmethod
    def _validate_leads(cls, leads: list[int]) -> list[int]:
        if any(lead < 1 for lead in leads):
            raise ValueError(f"lead_months must all be >= 1, got {leads!r}")
        return sorted(set(leads))


class RetrainScheduleUpdate(BaseModel):
    """Partial update payload for a retraining schedule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str | None = Field(default=None, min_length=1)
    enabled: bool | None = None
    interval_type: RetrainIntervalType | None = None
    interval_value: str | None = Field(default=None, min_length=1)
    target_variables: list[Literal["snow_cover_anomaly", "lst_anomaly"]] | None = None
    lead_months: list[int] | None = None
    sync_sources_before_retrain: bool | None = None
    auto_promote_on_improvement: bool | None = None
    max_rmse_regression_pct: float | None = Field(default=None, ge=0.0, le=50.0)


class RetrainScheduleConfig(BaseModel):
    """Persisted recurring retraining schedule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schedule_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    enabled: bool
    interval_type: RetrainIntervalType
    interval_value: str = Field(min_length=1)
    target_variables: list[Literal["snow_cover_anomaly", "lst_anomaly"]] = Field(min_length=1)
    lead_months: list[int] = Field(min_length=1)
    sync_sources_before_retrain: bool
    auto_promote_on_improvement: bool
    max_rmse_regression_pct: float = Field(default=0.0, ge=0.0)
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("lead_months")
    @classmethod
    def _validate_leads(cls, leads: list[int]) -> list[int]:
        return RetrainScheduleCreate._validate_leads(leads)


class RetrainRunRecord(BaseModel):
    """Immutable audit record for one scheduled or manual retraining execution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str = Field(min_length=1)
    schedule_id: str | None = None
    trigger: RetrainTrigger
    status: RetrainRunStatus
    data_cutoff_date: date
    dataset_versions_used: dict[str, str] = Field(default_factory=dict)
    champion_metrics: dict[str, float] = Field(default_factory=dict)
    candidate_metrics: dict[str, float] = Field(default_factory=dict)
    promotion_decision: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    error_message: str | None = None


class PredictionCreate(BaseModel):
    """Payload to log a new seasonal anomaly prediction into the accuracy ledger."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prediction_id: str | None = None
    query_id: str | None = None
    model_version: str = Field(min_length=1)
    issuance_date: date
    target_date: date
    lead_months: int = Field(ge=1)
    unit_id: str = Field(min_length=1)
    subregion: str = Field(min_length=1)
    target_variable: str = Field(min_length=1)
    combined_pred: float = Field(allow_inf_nan=False)
    lower_bound: float = Field(allow_inf_nan=False)
    upper_bound: float = Field(allow_inf_nan=False)
    expert_weights: dict[str, float] = Field(default_factory=dict)
    expert_predictions: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_bounds_and_dates(self) -> PredictionCreate:
        if self.target_date < self.issuance_date:
            raise ValueError("target_date must be >= issuance_date")
        if not (
            math.isfinite(self.combined_pred)
            and math.isfinite(self.lower_bound)
            and math.isfinite(self.upper_bound)
        ):
            raise ValueError("Prediction values and bounds must be finite")
        if self.lower_bound > self.upper_bound:
            raise ValueError("lower_bound must be <= upper_bound")
        return self


class PredictionRecord(BaseModel):
    """Persisted forecast prediction with optional realized verification outcome."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prediction_id: str = Field(min_length=1)
    query_id: str | None = None
    model_version: str = Field(min_length=1)
    issuance_date: date
    target_date: date
    lead_months: int = Field(ge=1)
    unit_id: str = Field(min_length=1)
    subregion: str = Field(min_length=1)
    target_variable: str = Field(min_length=1)
    combined_pred: float
    lower_bound: float
    upper_bound: float
    expert_weights: dict[str, float] = Field(default_factory=dict)
    expert_predictions: dict[str, float] = Field(default_factory=dict)
    realized_value: float | None = None
    abs_error: float | None = None
    covered_by_interval: bool | None = None
    verification_status: VerificationStatus = "pending"


class QueryAuditCreate(BaseModel):
    """Payload to record a user query and model provenance in the Questions Asked log."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query_id: str | None = None
    asked_at: datetime | None = None
    question_text: str = Field(min_length=1)
    parsed_intent: dict[str, Any] = Field(default_factory=dict)
    data_sources_used: list[dict[str, Any]] = Field(default_factory=list)
    model_version: str = Field(default="geoharvest_ai_v0.2", min_length=1)
    activated_experts: list[str] = Field(default_factory=list)
    expert_weights: dict[str, float] = Field(default_factory=dict)
    summary_answer: str = Field(min_length=1)
    latency_ms: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    prediction_ids: list[str] = Field(default_factory=list)
    predictions: list[PredictionCreate] = Field(default_factory=list)
    verification_summary: dict[str, Any] = Field(default_factory=dict)


class QueryAuditRecord(BaseModel):
    """Persisted audit record for every question asked against GeoHarvest AI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query_id: str = Field(min_length=1)
    asked_at: datetime
    question_text: str = Field(min_length=1)
    parsed_intent: dict[str, Any] = Field(default_factory=dict)
    data_sources_used: list[dict[str, Any]] = Field(default_factory=list)
    model_version: str = Field(min_length=1)
    activated_experts: list[str] = Field(default_factory=list)
    expert_weights: dict[str, float] = Field(default_factory=dict)
    summary_answer: str = Field(min_length=1)
    latency_ms: float = Field(ge=0.0)
    prediction_ids: list[str] = Field(default_factory=list)
    verification_summary: dict[str, Any] = Field(default_factory=dict)


class AccuracySummary(BaseModel):
    """Aggregated forecast verification scoreboard and forecast-vs-realized ledger."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_predictions: int = Field(ge=0)
    verified_count: int = Field(ge=0)
    pending_count: int = Field(ge=0)
    rmse: float | None = None
    mae: float | None = None
    empirical_coverage: float | None = Field(default=None, ge=0.0, le=1.0)
    per_expert_mae: dict[str, float] = Field(default_factory=dict)
    per_expert_mean_weight: dict[str, float] = Field(default_factory=dict)
    records: list[PredictionRecord] = Field(default_factory=list)


class ObservatoryAOIOption(BaseModel):
    """Metadata describing an Area of Interest selectable inside the AI Observatory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    aoi_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    source: Literal["default", "saved"]
    area_km2: float = Field(default=0.0, ge=0.0)
    crs: str = Field(default="EPSG:4326")
    geometry_type: str = Field(default="Polygon")
    bbox: list[float] = Field(default_factory=list)
    file_name: str = Field(min_length=1)
    is_default: bool = False
    created_at: str | None = None
    download_url: str | None = None


class ObservatoryAOIState(BaseModel):
    """Active Observatory AOI selection paired with all available AOI options."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    active_aoi_id: str = Field(min_length=1)
    active_aoi: ObservatoryAOIOption
    available_aois: list[ObservatoryAOIOption] = Field(default_factory=list)


class FieldDatasetRecord(BaseModel):
    """Persisted physical/field observation dataset with strict 4-purpose anti-leakage lock."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    instrument_type: InstrumentType
    purpose: DatasetPurpose
    support_type: SpatialSupportType = "point_aws"
    subregion_hint: str | None = None
    default_timezone: str = Field(min_length=1)
    timezone_confirmed: bool
    row_count: int = Field(ge=0)
    valid_row_count: int = Field(ge=0)
    flagged_row_count: int = Field(ge=0)
    duplicate_count: int = Field(ge=0)
    date_start_utc: str | None = None
    date_end_utc: str | None = None
    parameters: list[str] = Field(default_factory=list)
    stations: list[str] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    purpose_locked: bool = False
    linked_source_id: str | None = None
    created_at: datetime
    archived: bool = False


class FieldObservationRecord(BaseModel):
    """Persisted standardized physical observation row stored in SQLite."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    obs_id: str = Field(min_length=1)
    dataset_id: str = Field(min_length=1)
    purpose: DatasetPurpose
    station_id: str = Field(min_length=1)
    observed_at_utc: str = Field(min_length=1)
    parameter: str = Field(min_length=1)
    raw_value: str
    raw_unit: str | None = None
    standard_value: float | None = None
    standard_unit: str = Field(min_length=1)
    categorical_value: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    elevation_m: float | None = None
    subregion: str | None = None
    qc_status: ObservationQCStatus
    qc_flags: list[str] = Field(default_factory=list)
    is_duplicate: bool = False


class FieldPurposeAuditRecord(BaseModel):
    """Immutable audit log entry for dataset purpose mutations."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    audit_id: str = Field(min_length=1)
    dataset_id: str = Field(min_length=1)
    old_purpose: DatasetPurpose
    new_purpose: DatasetPurpose
    reason: str
    changed_at: datetime


class FieldCubeComparisonPoint(BaseModel):
    """Single paired monthly observation comparing aggregated station data against cube value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    month: str = Field(min_length=1)
    field_mean: float
    field_count: int = Field(ge=1)
    cube_value: float
    diff: float


class FieldCubeComparisonResult(BaseModel):
    """Station-vs-cube discrepancy metrics with explicit spatial-support governance note."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dataset_id: str | None = None
    station_id: str | None = None
    parameter: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    cube_path: str = Field(min_length=1)
    matched_unit_id: str = Field(min_length=1)
    matched_subregion: str = Field(min_length=1)
    matched_elevation_band_m: tuple[int, int]
    obs_support: SpatialSupportType
    target_support: SpatialSupportType
    spatial_support_compatible: bool
    support_note: str
    n_paired_months: int = Field(ge=0)
    bias: float | None = None
    rmse: float | None = None
    mae: float | None = None
    correlation: float | None = None
    series: list[FieldCubeComparisonPoint] = Field(default_factory=list)


__all__ = [
    "AccuracySummary",
    "AlgorithmEvent",
    "DataSourceBase",
    "DataSourceConfig",
    "DataSourceCoverageStatus",
    "DataSourceCreate",
    "DataSourceProvider",
    "DataSourceUpdate",
    "DatasetPurpose",
    "DownloadVersionState",
    "DownloadVersionSummary",
    "FieldCubeComparisonPoint",
    "FieldCubeComparisonResult",
    "FieldDatasetRecord",
    "FieldObservationRecord",
    "FieldPurposeAuditRecord",
    "FreshnessStatus",
    "ObservatoryAOIOption",
    "ObservatoryAOIState",
    "PredictionCreate",
    "PredictionRecord",
    "QueryAuditCreate",
    "QueryAuditRecord",
    "RetrainIntervalType",
    "RetrainRunRecord",
    "RetrainRunStatus",
    "RetrainScheduleConfig",
    "RetrainScheduleCreate",
    "RetrainScheduleUpdate",
    "RetrainTrigger",
    "VerificationStatus",
]


class AlgorithmEvent(BaseModel):
    """One observed execution or measurement, scoped to a run and forecast task."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    node: str
    message: str
    target: str = ""
    lead: int = 0
    period: str = ""
    samples: int = Field(default=0, ge=0)
    metrics: dict[str, float] = Field(default_factory=dict)
    synthetic: bool | None = None

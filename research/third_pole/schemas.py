"""Dynamic Pydantic v2 Schemas for Third Pole Research Entities & Physics Diagnostics."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator
from shapely import wkt as shapely_wkt


class DataSourceSchema(BaseModel):
    source_id: str = Field(..., min_length=2, max_length=64)
    name: str
    provider: str
    origin_class: str
    historical_coverage: str
    temporal_resolution: str
    spatial_resolution: str
    access_type: str
    issue_time_forecast_safe: bool = False
    allow_synthetic_fallback: bool = False
    official_url: str
    primary_purpose: str
    leakage_notes: str = ""

    @field_validator("allow_synthetic_fallback")
    @classmethod
    def forbid_synthetic_fallback(cls, v: bool) -> bool:
        if v:
            raise ValueError("Research data sources must never allow synthetic demo fallbacks.")
        return v


class ParameterSchema(BaseModel):
    parameter_id: str = Field(..., min_length=2, max_length=16)
    name: str
    symbol: str
    family: str
    priority_tier: str = "priority_40"
    unit: str
    valid_min: float
    valid_max: float
    primary_source_id: str
    secondary_source_id: str
    calculation_method: str
    temporal_resolution: str
    spatial_resolution: str
    uncertainty_level: str = "medium"
    snowfall_relevance: str = "Medium"
    flash_flood_relevance: str = "Medium"
    applicable_hazards: List[str] = Field(default_factory=list)
    is_static: bool = False

    @field_validator("valid_max")
    @classmethod
    def check_bounds(cls, v: float, info) -> float:
        vmin = info.data.get("valid_min")
        if vmin is not None and v <= vmin:
            raise ValueError(f"valid_max ({v}) must exceed valid_min ({vmin})")
        return v


class EquationSchema(BaseModel):
    equation_id: str = Field(..., min_length=2, max_length=16)
    name: str
    domain: str
    latex_formula: str
    symbolic_expression: str
    input_parameters: List[str] = Field(default_factory=list)
    output_parameters: List[str] = Field(default_factory=list)
    constraint_mode: str = "soft_physics_loss"
    physical_interpretation: str
    ladakh_adaptation_notes: str = ""
    reference_citation: str = ""


class DependencyEdgeSchema(BaseModel):
    dependency_id: str = Field(..., min_length=2, max_length=16)
    source_param_id: str
    target_param_id: str
    interaction_type: str
    physical_mechanism: str
    regime_condition: str = "all"
    equation_id: Optional[str] = None
    hazard_scope: List[str] = Field(default_factory=list)
    characteristic_lag: str = "0h"


class HistoricalEventSchema(BaseModel):
    event_id: str = Field(..., min_length=2, max_length=64)
    event_type: str
    event_subtype: str
    location_name: str
    district: str
    catchment_name: str
    start_time: datetime
    end_time: datetime
    time_uncertainty: str = "exact"
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    geometry: str
    elevation: Optional[float] = Field(default=None, ge=-500.0, le=9000.0)
    intensity: Optional[float] = None
    intensity_unit: Optional[str] = None
    trigger: str
    ground_station_id: Optional[str] = None
    forecast_available: bool = False
    source: str
    source_url: Optional[str] = None
    verification_status: str = "unverified"
    confidence_level: str = "medium"
    notes: Optional[str] = None

    @field_validator("geometry")
    @classmethod
    def validate_wkt_geometry(cls, v: str) -> str:
        geom = shapely_wkt.loads(v)
        if not geom.is_valid or geom.is_empty:
            raise ValueError(f"Invalid or empty WKT geometry: {v}")
        return geom.wkt

    @field_validator("end_time")
    @classmethod
    def check_time_order(cls, v: datetime, info) -> datetime:
        start = info.data.get("start_time")
        if start is not None and v < start:
            raise ValueError("end_time cannot precede start_time")
        return v


class GroundStationSchema(BaseModel):
    station_id: str = Field(..., min_length=2, max_length=64)
    source_id: str
    provider_station_id: str
    station_name: str
    station_type: str
    operational_status: str = "active"
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    elevation_m: Optional[float] = None
    vertical_datum: Optional[str] = None
    waterbody_name: Optional[str] = None
    upstream_area_km2: Optional[float] = None
    reporting_timezone: str = "UTC"
    access_classification: str = "institutional_restricted"
    metadata_evidence: dict = Field(default_factory=dict)


class SnowfallPhysicsDiagnosticRequest(BaseModel):
    temp_c: float = Field(..., ge=-80.0, le=55.0)
    rh_percent: float = Field(..., ge=0.0, le=100.0)
    pressure_hpa: float = Field(..., ge=300.0, le=1080.0)
    wind_speed_ms: float = Field(..., ge=0.0, le=100.0)
    wind_dir_deg: float = Field(..., ge=0.0, le=360.0)
    slope_deg: float = Field(..., ge=0.0, le=85.0)
    aspect_deg: float = Field(..., ge=0.0, le=360.0)
    total_precip_mm_h: float = Field(..., ge=0.0, le=300.0)
    snow_depth_change_cm_h: float = Field(default=0.0, ge=-100.0, le=200.0)
    moisture_convergence: float = Field(default=0.0)


class FlashFloodPhysicsDiagnosticRequest(BaseModel):
    liquid_rain_mm_h: float = Field(..., ge=0.0, le=300.0)
    snowmelt_mm_h: float = Field(default=0.0, ge=0.0, le=50.0)
    soil_saturation_frac: float = Field(..., ge=0.0, le=1.0)
    k_sat_mm_h: float = Field(..., gt=0.0, le=1000.0)
    slope_deg: float = Field(..., ge=0.0, le=85.0)
    drainage_area_km2: float = Field(..., gt=0.0)
    q_current_m3s: float = Field(..., ge=0.0)
    q_previous_m3s: float = Field(..., ge=0.0)
    dt_hours: float = Field(default=1.0, gt=0.0)
    flood_threshold_m3s: Optional[float] = Field(default=None, ge=0.0)
    frozen_ground: bool = False

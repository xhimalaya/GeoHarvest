"""Strict, immutable Pydantic v2 wire contracts for GeoHarvest AI."""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SubRegion = Literal["Leh", "Nubra", "Zanskar", "Changthang"]
TargetVariable = Literal["snow_cover_anomaly", "lst_anomaly"]
SpatialSupportType = Literal[
    "point_aws",
    "zonal_subbasin",
    "elevation_band",
    "gridded_raster",
]


class SpatialUnit(BaseModel):
    """Canonical spatial forecasting unit stratified by sub-region and elevation band."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    unit_id: str = Field(min_length=1)
    basin: str = Field(default="Indus_Ladakh", min_length=1)
    subregion: SubRegion | str
    elevation_band_m: tuple[int, int]
    area_km2: float = Field(gt=0.0, allow_inf_nan=False)
    centroid_lat: float = Field(ge=-90.0, le=90.0, allow_inf_nan=False)
    centroid_lon: float = Field(ge=-180.0, le=180.0, allow_inf_nan=False)
    support_type: SpatialSupportType = "elevation_band"

    @field_validator("subregion")
    @classmethod
    def _validate_subregion_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("subregion must be a non-empty string")
        return value

    @field_validator("elevation_band_m")
    @classmethod
    def _validate_elevation_band(cls, value: tuple[int, int]) -> tuple[int, int]:
        low, high = value
        if low < 0 or low >= high:
            raise ValueError(f"elevation_band_m must satisfy 0 <= low < high, got {value!r}")
        return value


class NeuronInput(BaseModel):
    """Stateless input contract for parameter processor ('neuron') execution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str = Field(min_length=1)
    spatial_units: list[SpatialUnit] = Field(min_length=1)
    issuance_date: date
    target_date: date
    lead_months: int = Field(ge=0)
    cube_path: str = Field(min_length=1)
    quality_flags: dict[str, str] = Field(default_factory=dict)

    @field_validator("spatial_units")
    @classmethod
    def _validate_unique_unit_ids(cls, units: list[SpatialUnit]) -> list[SpatialUnit]:
        seen: set[str] = set()
        for unit in units:
            if unit.unit_id in seen:
                raise ValueError(f"Duplicate unit_id in spatial_units: {unit.unit_id!r}")
            seen.add(unit.unit_id)
        return units

    @model_validator(mode="after")
    def _validate_temporal_order(self) -> NeuronInput:
        if self.target_date < self.issuance_date:
            raise ValueError(
                f"target_date ({self.target_date}) must be >= issuance_date ({self.issuance_date})"
            )
        return self


class NeuronOutput(BaseModel):
    """Stateless output contract emitted by parameter processors ('neurons')."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    neuron_name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    variable: str = Field(min_length=1)
    values_by_unit: dict[str, float | None]
    uncertainty_by_unit: dict[str, float]
    quality_score_by_unit: dict[str, float]
    missing_fraction_by_unit: dict[str, float]
    flagged_units: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("values_by_unit")
    @classmethod
    def _validate_finite_values(cls, mapping: dict[str, float | None]) -> dict[str, float | None]:
        for unit_id, val in mapping.items():
            if val is not None and not math.isfinite(val):
                raise ValueError(f"values_by_unit[{unit_id!r}] must be finite or None, got {val!r}")
        return mapping

    @field_validator("uncertainty_by_unit")
    @classmethod
    def _validate_uncertainty(cls, mapping: dict[str, float]) -> dict[str, float]:
        for unit_id, val in mapping.items():
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(
                    f"uncertainty_by_unit[{unit_id!r}] must be finite and >= 0.0, got {val!r}"
                )
        return mapping

    @field_validator("quality_score_by_unit")
    @classmethod
    def _validate_quality_scores(cls, mapping: dict[str, float]) -> dict[str, float]:
        for unit_id, val in mapping.items():
            if not math.isfinite(val) or not (0.0 <= val <= 1.0):
                raise ValueError(
                    f"quality_score_by_unit[{unit_id!r}] must be in [0.0, 1.0], got {val!r}"
                )
        return mapping

    @field_validator("missing_fraction_by_unit")
    @classmethod
    def _validate_missing_fractions(cls, mapping: dict[str, float]) -> dict[str, float]:
        for unit_id, val in mapping.items():
            if not math.isfinite(val) or not (0.0 <= val <= 1.0):
                raise ValueError(
                    f"missing_fraction_by_unit[{unit_id!r}] must be in [0.0, 1.0], got {val!r}"
                )
        return mapping


class ExpertForecast(BaseModel):
    """Typed probabilistic anomaly forecast emitted by a competing scientific expert."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expert_name: str = Field(min_length=1)
    pathway_type: str = Field(min_length=1)
    issuance_date: date
    target_date: date
    lead_months: int = Field(ge=1)
    unit_id: str = Field(min_length=1)
    target_variable: TargetVariable
    point_pred: float = Field(allow_inf_nan=False)
    pred_std: float = Field(gt=0.0, allow_inf_nan=False)
    available_modalities: list[str]
    physics_flags: list[str] = Field(default_factory=list)

    @field_validator("point_pred")
    @classmethod
    def _validate_point_pred_finite(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(f"point_pred must be finite, got {value!r}")
        return value

    @field_validator("pred_std")
    @classmethod
    def _validate_pred_std_positive_finite(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(f"pred_std must be finite and > 0, got {value!r}")
        return value

    @model_validator(mode="after")
    def _validate_temporal_order(self) -> ExpertForecast:
        if self.target_date < self.issuance_date:
            raise ValueError(
                f"target_date ({self.target_date}) must be >= issuance_date ({self.issuance_date})"
            )
        return self


__all__ = [
    "ExpertForecast",
    "NeuronInput",
    "NeuronOutput",
    "SpatialSupportType",
    "SpatialUnit",
    "SubRegion",
    "TargetVariable",
]

"""Strict frozen Pydantic v2 wire contracts for GeoHarvest Atlas (Phase 6)."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from geoharvest_ai.contracts.schemas import TargetVariable

AtlasIntentType = Literal[
    "seasonal_forecast",
    "field_vs_cube_comparison",
    "causal_driver_analysis",
    "system_observatory_status",
]

LLMMode = Literal["ollama", "deterministic_fallback"]

CANONICAL_LADAKH_SUBREGIONS: tuple[str, ...] = ("Leh", "Nubra", "Zanskar", "Changthang")

_SUBREGION_LOOKUP: dict[str, str] = {
    "leh": "Leh",
    "nubra": "Nubra",
    "zanskar": "Zanskar",
    "changthang": "Changthang",
}


def normalize_subregions(raw_subregions: list[str] | None) -> list[str]:
    """Normalize sub-region strings to canonical Ladakh names, defaulting to all 4."""
    if not raw_subregions:
        return list(CANONICAL_LADAKH_SUBREGIONS)
    normalized: list[str] = []
    for item in raw_subregions:
        cleaned = str(item).strip().lower()
        if cleaned in ("all", "ladakh", "indus_ladakh", "third_pole", ""):
            return list(CANONICAL_LADAKH_SUBREGIONS)
        matched = _SUBREGION_LOOKUP.get(cleaned)
        if matched is None:
            for key, canon in _SUBREGION_LOOKUP.items():
                if key in cleaned:
                    matched = canon
                    break
        if matched is not None and matched not in normalized:
            normalized.append(matched)
    return normalized or list(CANONICAL_LADAKH_SUBREGIONS)


class ParsedAtlasQuery(BaseModel):
    """Structured scientific query extracted by Ollama JSON-schema mode or deterministic parser."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    intent: AtlasIntentType
    subregions: list[str] = Field(default_factory=lambda: list(CANONICAL_LADAKH_SUBREGIONS))
    target_variable: TargetVariable = "snow_cover_anomaly"
    lead_months: int = Field(default=1, ge=1, le=6)
    issuance_date: date | None = None
    field_dataset_id: str | None = None
    station_id: str | None = None
    parameter: str | None = None
    raw_question: str = Field(min_length=1)

    @field_validator("subregions", mode="before")
    @classmethod
    def _validate_subregions(cls, value: Any) -> list[str]:
        if value is None:
            return list(CANONICAL_LADAKH_SUBREGIONS)
        if isinstance(value, str):
            return normalize_subregions([value])
        if isinstance(value, list):
            return normalize_subregions([str(v) for v in value])
        return list(CANONICAL_LADAKH_SUBREGIONS)


class AtlasAskRequest(BaseModel):
    """Request payload for the full LangGraph GeoHarvest Atlas natural-language workflow."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str = Field(min_length=1)
    cube_path: str | None = None
    issuance_date: date | None = None
    include_gnn: bool = True
    log_to_observatory: bool = True


class AtlasForecastRequest(BaseModel):
    """Headless deterministic seasonal anomaly forecast request (zero LLM involvement)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    subregions: list[str] = Field(default_factory=lambda: list(CANONICAL_LADAKH_SUBREGIONS))
    target_variable: TargetVariable = "snow_cover_anomaly"
    lead_months: int = Field(default=1, ge=1, le=6)
    issuance_date: date | None = None
    cube_path: str | None = None
    include_gnn: bool = True
    log_to_observatory: bool = False

    @field_validator("subregions", mode="before")
    @classmethod
    def _validate_subregions(cls, value: Any) -> list[str]:
        if value is None:
            return list(CANONICAL_LADAKH_SUBREGIONS)
        if isinstance(value, str):
            return normalize_subregions([value])
        if isinstance(value, list):
            return normalize_subregions([str(v) for v in value])
        return list(CANONICAL_LADAKH_SUBREGIONS)


class AtlasForecastResponse(BaseModel):
    """Calibrated headless seasonal anomaly forecast response emitted by Phases 1-5."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    issuance_date: date
    target_date: date
    target_variable: TargetVariable
    lead_months: int = Field(ge=1, le=6)
    experiment_id: str = Field(default="E09", min_length=1)
    execution_plan: list[str] = Field(default_factory=list)
    data_sources_used: list[dict[str, Any]] = Field(default_factory=list)
    forecasts: list[dict[str, Any]] = Field(default_factory=list)
    vram_events: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float = Field(ge=0.0)


class AtlasAskResponse(BaseModel):
    """Grounded scientific response from the GeoHarvest Atlas LangGraph orchestrator."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query_id: str = Field(min_length=1)
    parsed_query: ParsedAtlasQuery
    execution_plan: list[str] = Field(default_factory=list)
    data_sources_used: list[dict[str, Any]] = Field(default_factory=list)
    forecasts: list[dict[str, Any]] = Field(default_factory=list)
    comparison_result: dict[str, Any] | None = None
    causal_drivers: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    scientific_explanation: str = Field(min_length=1)
    grounding_verified: bool
    llm_mode: LLMMode = "ollama"
    vram_events: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float = Field(ge=0.0)


__all__ = [
    "AtlasAskRequest",
    "AtlasAskResponse",
    "AtlasForecastRequest",
    "AtlasForecastResponse",
    "AtlasIntentType",
    "CANONICAL_LADAKH_SUBREGIONS",
    "LLMMode",
    "ParsedAtlasQuery",
    "normalize_subregions",
]

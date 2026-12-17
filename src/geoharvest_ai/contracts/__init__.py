"""Typed Pydantic v2 wire contracts for stateless, pod-ready inter-layer exchange."""

from geoharvest_ai.contracts.schemas import (
    ExpertForecast,
    NeuronInput,
    NeuronOutput,
    SpatialSupportType,
    SpatialUnit,
    SubRegion,
    TargetVariable,
)
from geoharvest_ai.contracts.spatial import (
    ZONAL_SUPPORT_TYPES,
    check_spatial_support_compatibility,
)

__all__ = [
    "ExpertForecast",
    "NeuronInput",
    "NeuronOutput",
    "SpatialSupportType",
    "SpatialUnit",
    "SubRegion",
    "TargetVariable",
    "ZONAL_SUPPORT_TYPES",
    "check_spatial_support_compatibility",
]

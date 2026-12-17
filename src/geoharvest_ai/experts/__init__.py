"""Competing scientific pathways and Physics-Constrained GNN forecasting experts."""

from geoharvest_ai.experts.atmospheric import AtmosphericExpert
from geoharvest_ai.experts.base import (
    BaseExpert,
    PreparedTrainingData,
    month_to_season,
    resolve_source_availability,
)
from geoharvest_ai.experts.climatology import ClimatologyPersistenceExpert
from geoharvest_ai.experts.device import (
    VRAMGuardReport,
    get_amp_context,
    select_torch_device,
    torch_memory_guard,
)
from geoharvest_ai.experts.gnn_expert import (
    PhysicsConstrainedGraphExpert,
    StaticGNNExpert,
    build_spatial_unit_graph,
)
from geoharvest_ai.experts.registry import (
    ExpertRegistry,
    create_expert,
    get_expert,
    list_experts,
    register_expert,
)
from geoharvest_ai.experts.satellite import SatelliteRemoteSensingExpert
from geoharvest_ai.experts.seas5 import DynamicalSEAS5Expert
from geoharvest_ai.experts.thermodynamic import ThermodynamicExpert

__all__ = [
    "AtmosphericExpert",
    "BaseExpert",
    "ClimatologyPersistenceExpert",
    "DynamicalSEAS5Expert",
    "ExpertRegistry",
    "PhysicsConstrainedGraphExpert",
    "PreparedTrainingData",
    "SatelliteRemoteSensingExpert",
    "StaticGNNExpert",
    "ThermodynamicExpert",
    "VRAMGuardReport",
    "build_spatial_unit_graph",
    "create_expert",
    "get_amp_context",
    "get_expert",
    "list_experts",
    "month_to_season",
    "register_expert",
    "resolve_source_availability",
    "select_torch_device",
    "torch_memory_guard",
]

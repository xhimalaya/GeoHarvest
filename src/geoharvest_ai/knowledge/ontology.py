"""Symbolic Third Pole physical ontology loader, graph queries, and Tigramite constraints."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

import networkx as nx
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

OntologyCategory = Literal[
    "cryosphere",
    "thermal",
    "atmospheric",
    "radiative",
    "hydrological",
    "remote_sensing",
    "teleconnection",
    "dynamical_forecast",
]

ExpectedSign = Literal["positive", "negative", "ambiguous"]

_TARGET_ALIAS_TO_PHYSICAL: dict[str, str] = {
    "snow_cover_anomaly": "snow_cover_pct",
    "lst_anomaly": "lst_c",
}


class OntologyEquation(BaseModel):
    """Physical equation reference backing ontology relationships."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    equation_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    formula: str = Field(min_length=1)
    description: str = Field(min_length=1)
    citation: str = Field(min_length=1)


class OntologyNode(BaseModel):
    """Physical variable node in the Third Pole symbolic ontology."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    category: OntologyCategory
    units: str = Field(min_length=1)
    valid_range: tuple[float, float]
    exogenous_driver: bool
    description: str = Field(min_length=1)

    @field_validator("valid_range")
    @classmethod
    def _validate_range(cls, value: tuple[float, float]) -> tuple[float, float]:
        low, high = value
        if not (math.isfinite(low) and math.isfinite(high)) or low >= high:
            raise ValueError(f"valid_range must be finite with low < high, got {value!r}")
        return value


class OntologyEdge(BaseModel):
    """Directed physical causal relationship between two ontology variables."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    relationship: str = Field(min_length=1)
    expected_sign: ExpectedSign
    allowed_lags_months: list[int] = Field(min_length=1)
    forbidden_reverse: bool
    equation_id: str = Field(min_length=1)
    citation: str = Field(min_length=1)

    @field_validator("allowed_lags_months")
    @classmethod
    def _validate_lags(cls, lags: list[int]) -> list[int]:
        if any(lag < 1 for lag in lags):
            raise ValueError(f"allowed_lags_months must all be >= 1, got {lags!r}")
        if len(set(lags)) != len(lags):
            raise ValueError(f"allowed_lags_months must not contain duplicates, got {lags!r}")
        return sorted(lags)


class PhysicalOntologyConfig(BaseModel):
    """Validated top-level schema for ``configs/physical_ontology.yaml``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(min_length=1)
    region: str = Field(min_length=1)
    nodes: list[OntologyNode] = Field(min_length=1)
    edges: list[OntologyEdge] = Field(min_length=1)
    equations: dict[str, OntologyEquation] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_graph_consistency(self) -> PhysicalOntologyConfig:
        node_map: dict[str, OntologyNode] = {}
        for node in self.nodes:
            if node.name in node_map:
                raise ValueError(f"Duplicate ontology node: {node.name!r}")
            node_map[node.name] = node

        seen_edges: set[tuple[str, str]] = set()
        for edge in self.edges:
            if edge.source not in node_map:
                raise ValueError(f"Edge references unknown source node: {edge.source!r}")
            if edge.target not in node_map:
                raise ValueError(f"Edge references unknown target node: {edge.target!r}")
            if edge.source == edge.target:
                raise ValueError(f"Self-loop edge not permitted in ontology: {edge.source!r}")
            if edge.equation_id not in self.equations:
                raise ValueError(
                    f"Edge {edge.source}->{edge.target} references unknown equation_id: "
                    f"{edge.equation_id!r}"
                )
            pair = (edge.source, edge.target)
            if pair in seen_edges:
                raise ValueError(f"Duplicate ontology edge: {pair!r}")
            seen_edges.add(pair)

            src_node = node_map[edge.source]
            tgt_node = node_map[edge.target]
            if tgt_node.exogenous_driver and not src_node.exogenous_driver:
                raise ValueError(
                    f"Endogenous variable {edge.source!r} cannot point into exogenous driver "
                    f"{edge.target!r}"
                )

        return self


class PhysicalKnowledgeGraph:
    """In-memory NetworkX directed graph over the validated Third Pole physical ontology."""

    def __init__(self, config: PhysicalOntologyConfig) -> None:
        self._config = config
        self._nodes: dict[str, OntologyNode] = {node.name: node for node in config.nodes}
        self._edges: dict[tuple[str, str], OntologyEdge] = {
            (edge.source, edge.target): edge for edge in config.edges
        }
        graph: nx.DiGraph = nx.DiGraph(version=config.version, region=config.region)
        for node in config.nodes:
            graph.add_node(node.name, **node.model_dump())
        for edge in config.edges:
            graph.add_edge(edge.source, edge.target, **edge.model_dump())
        self._graph = graph

    @classmethod
    def from_yaml(
        cls, path: Path | str = "configs/physical_ontology.yaml"
    ) -> PhysicalKnowledgeGraph:
        """Load and strictly validate a physical ontology YAML file."""
        yaml_path = Path(path)
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected YAML mapping in {yaml_path}, got {type(raw).__name__}")
        config = PhysicalOntologyConfig.model_validate(raw)
        return cls(config)

    @property
    def config(self) -> PhysicalOntologyConfig:
        """Return the immutable Pydantic ontology configuration."""
        return self._config

    @property
    def graph(self) -> nx.DiGraph:
        """Return a defensive copy of the underlying NetworkX DiGraph."""
        return self._graph.copy()

    @property
    def node_names(self) -> tuple[str, ...]:
        """Return all ontology variable names in declaration order."""
        return tuple(self._nodes.keys())

    def get_node(self, name: str) -> OntologyNode:
        """Return the ``OntologyNode`` for ``name`` or raise ``KeyError``."""
        if name not in self._nodes:
            raise KeyError(f"Unknown ontology node: {name!r}")
        return self._nodes[name]

    def get_edge(self, source: str, target: str) -> OntologyEdge | None:
        """Return the declared ``OntologyEdge`` for ``(source, target)`` if present."""
        return self._edges.get((source, target))

    def get_candidate_drivers(self, target_var: str, max_hops: int = 2) -> list[str]:
        """Return sorted upstream ancestor variables within ``max_hops`` of ``target_var``."""
        if target_var not in self._nodes:
            raise KeyError(f"Unknown ontology target variable: {target_var!r}")
        if max_hops < 1:
            raise ValueError(f"max_hops must be >= 1, got {max_hops}")

        visited: set[str] = {target_var}
        drivers: set[str] = set()
        queue: deque[tuple[str, int]] = deque([(target_var, 0)])

        while queue:
            current, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for pred in self._graph.predecessors(current):
                if pred not in visited:
                    visited.add(pred)
                    drivers.add(str(pred))
                    queue.append((str(pred), depth + 1))

        return sorted(drivers)

    def is_edge_physically_allowed(self, source: str, target: str) -> bool:
        """Return whether directed causal edge ``source -> target`` is physically permitted.

        Strictly blocks:
          - Any edge from an endogenous variable into an ``exogenous_driver=True`` variable.
          - Any undeclared edge targeting an ``exogenous_driver=True`` variable.
          - Any reverse of an ontology edge marked ``forbidden_reverse=True``.
        """
        src_node = self.get_node(source)
        tgt_node = self.get_node(target)

        if source == target:
            return not tgt_node.exogenous_driver

        if (source, target) in self._edges:
            return True

        if tgt_node.exogenous_driver:
            return False

        reverse_edge = self._edges.get((target, source))
        if reverse_edge is not None and reverse_edge.forbidden_reverse:
            return False

        # Exogenous-to-endogenous or endogenous-to-endogenous non-forbidden edges are allowed
        _ = src_node
        return True

    def export_tigramite_link_assumptions(
        self,
        var_names: Sequence[str],
        tau_max: int = 3,
        *,
        include_contemporaneous: bool = False,
    ) -> dict[int, dict[tuple[int, int], str]]:
        """Translate ontology constraints into a Tigramite ``link_assumptions`` dictionary.

        - Physically forbidden edges and reverse links into exogenous drivers are omitted.
        - Autoregressive self-links ``(j, -tau)`` for ``tau in 1..tau_max`` are permitted on
          endogenous variables.
        """
        if tau_max < 1:
            raise ValueError(f"tau_max must be >= 1, got {tau_max}")

        names = list(var_names)
        for name in names:
            self.get_node(name)

        assumptions: dict[int, dict[tuple[int, int], str]] = {j: {} for j in range(len(names))}

        for j, target in enumerate(names):
            tgt_node = self.get_node(target)
            for i, source in enumerate(names):
                if i == j:
                    if not tgt_node.exogenous_driver:
                        for tau in range(1, tau_max + 1):
                            assumptions[j][(j, -tau)] = "-?>"
                    continue

                if not self.is_edge_physically_allowed(source, target):
                    continue

                declared = self._edges.get((source, target))
                if declared is not None:
                    lags = [tau for tau in declared.allowed_lags_months if 1 <= tau <= tau_max]
                else:
                    lags = list(range(1, tau_max + 1))

                for tau in lags:
                    assumptions[j][(i, -tau)] = "-?>"

                if include_contemporaneous:
                    reverse_allowed = self.is_edge_physically_allowed(target, source)
                    if reverse_allowed:
                        assumptions[j][(i, 0)] = "o?o"
                    else:
                        assumptions[j][(i, 0)] = "-?>"
                        assumptions[i][(j, 0)] = "<?-"

        return assumptions

    def validate_prediction_physics(
        self,
        target_var: str,
        predicted_anomaly: float,
        *,
        clim_mean: float | None = None,
        clim_std: float | None = None,
        context: Mapping[str, float] | None = None,
    ) -> list[str]:
        """Validate a predicted anomaly against physical range bounds and contextual consistency.

        Returns a list of violation/warning flags (empty list indicates physically valid).
        """
        phys_var = _TARGET_ALIAS_TO_PHYSICAL.get(target_var, target_var)
        node = self.get_node(phys_var)
        flags: list[str] = []

        if not math.isfinite(predicted_anomaly):
            flags.append(f"non_finite_prediction:{phys_var}")
            return flags

        if clim_mean is not None and clim_std is not None:
            if not (math.isfinite(clim_mean) and math.isfinite(clim_std)) or clim_std < 0.0:
                flags.append(f"invalid_climatology_parameters:{phys_var}")
            else:
                reconstructed = clim_mean + predicted_anomaly * clim_std
                low, high = node.valid_range
                if reconstructed < low:
                    flags.append(
                        f"below_valid_range:{phys_var}:{reconstructed:.3f}<{low:.3f}"
                    )
                elif reconstructed > high:
                    flags.append(
                        f"above_valid_range:{phys_var}:{reconstructed:.3f}>{high:.3f}"
                    )

        if context is not None:
            air_temp = context.get("air_temp_c")
            precip = context.get("precip_mm")
            snow_cov = context.get("snow_cover_pct")

            if phys_var == "snow_cover_pct":
                if (
                    predicted_anomaly > 2.0
                    and air_temp is not None
                    and precip is not None
                    and air_temp > 20.0
                    and precip <= 0.0
                ):
                    flags.append("inconsistent_extreme_snow_under_hot_dry_context")
                if (
                    predicted_anomaly < -2.5
                    and air_temp is not None
                    and precip is not None
                    and air_temp < -25.0
                    and precip > 100.0
                ):
                    flags.append("inconsistent_snow_loss_under_cold_heavy_precip")
            elif phys_var == "lst_c":
                if (
                    predicted_anomaly > 3.0
                    and air_temp is not None
                    and snow_cov is not None
                    and air_temp < -30.0
                    and snow_cov > 90.0
                ):
                    flags.append("inconsistent_extreme_lst_warming_under_cold_snowpack")

        return flags


__all__ = [
    "ExpectedSign",
    "OntologyCategory",
    "OntologyEdge",
    "OntologyEquation",
    "OntologyNode",
    "PhysicalKnowledgeGraph",
    "PhysicalOntologyConfig",
]

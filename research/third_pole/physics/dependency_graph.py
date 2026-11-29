"""Dynamic Physical Parameter Dependency Graph Engine (Database-Driven, Zero Hardcoded CSVs).

Constructs the directed physical interaction graph dynamically from whatever
parameters, equations, and dependency edges are registered in the database (or
supplied at runtime), supporting causal pathway queries, hazard subgraphs,
and GNN adjacency extraction.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple
from sqlalchemy.orm import Session

from research.third_pole.models import (
    ResearchDependencyEdge,
    ResearchEquation,
    ResearchParameter,
)


@dataclass(frozen=True)
class DependencyEdge:
    dependency_id: str
    source_param_id: str
    target_param_id: str
    interaction_type: str
    physical_mechanism: str
    regime_condition: str
    equation_id: Optional[str]
    hazard_scope: Tuple[str, ...]
    characteristic_lag: str


class PhysicalDependencyGraph:
    """Directed physical causal graph built dynamically from registered parameters & edges."""

    def __init__(
        self,
        parameters: Dict[str, Dict[str, Any]],
        edges: List[DependencyEdge],
        equations: Dict[str, Dict[str, Any]],
    ) -> None:
        self.parameters = parameters
        self.edges = edges
        self.equations = equations

        self._outgoing: Dict[str, List[DependencyEdge]] = {pid: [] for pid in parameters}
        self._incoming: Dict[str, List[DependencyEdge]] = {pid: [] for pid in parameters}

        for edge in edges:
            if edge.source_param_id not in self.parameters:
                raise ValueError(f"Unknown source_param_id {edge.source_param_id} in {edge.dependency_id}")
            if edge.target_param_id not in self.parameters:
                raise ValueError(f"Unknown target_param_id {edge.target_param_id} in {edge.dependency_id}")
            if edge.equation_id and edge.equation_id not in self.equations:
                raise ValueError(f"Unknown equation_id {edge.equation_id} in {edge.dependency_id}")
            self._outgoing[edge.source_param_id].append(edge)
            self._incoming[edge.target_param_id].append(edge)

    @classmethod
    def from_db(cls, db: Session) -> "PhysicalDependencyGraph":
        """Build the live dependency graph dynamically from database records."""
        params: Dict[str, Dict[str, Any]] = {}
        for p in db.query(ResearchParameter).all():
            params[p.parameter_id] = {
                "parameter_id": p.parameter_id,
                "name": p.name,
                "symbol": p.symbol,
                "family": p.family,
                "priority_tier": p.priority_tier,
                "unit": p.unit,
                "valid_min": p.valid_min,
                "valid_max": p.valid_max,
                "primary_source_id": p.primary_source_id,
                "secondary_source_id": p.secondary_source_id,
                "calculation_method": p.calculation_method,
                "temporal_resolution": p.temporal_resolution,
                "spatial_resolution": p.spatial_resolution,
                "uncertainty_level": p.uncertainty_level,
                "snowfall_relevance": p.snowfall_relevance,
                "flash_flood_relevance": p.flash_flood_relevance,
                "applicable_hazards": list(p.applicable_hazards or []),
                "is_static": p.is_static,
            }

        equations: Dict[str, Dict[str, Any]] = {}
        for eq in db.query(ResearchEquation).all():
            equations[eq.equation_id] = {
                "equation_id": eq.equation_id,
                "name": eq.name,
                "domain": eq.domain,
                "latex_formula": eq.latex_formula,
                "symbolic_expression": eq.symbolic_expression,
                "input_parameters": list(eq.input_parameters or []),
                "output_parameters": list(eq.output_parameters or []),
                "constraint_mode": eq.constraint_mode,
                "physical_interpretation": eq.physical_interpretation,
                "ladakh_adaptation_notes": eq.ladakh_adaptation_notes,
                "reference_citation": eq.reference_citation,
            }

        edges: List[DependencyEdge] = []
        for e in db.query(ResearchDependencyEdge).all():
            edges.append(
                DependencyEdge(
                    dependency_id=e.dependency_id,
                    source_param_id=e.source_param_id,
                    target_param_id=e.target_param_id,
                    interaction_type=e.interaction_type,
                    physical_mechanism=e.physical_mechanism,
                    regime_condition=e.regime_condition,
                    equation_id=e.equation_id,
                    hazard_scope=tuple(e.hazard_scope or []),
                    characteristic_lag=e.characteristic_lag,
                )
            )
        return cls(parameters=params, edges=edges, equations=equations)

    def find_causal_paths(
        self,
        source_param_id: str,
        target_param_id: str,
        max_depth: int = 8,
    ) -> List[List[str]]:
        if source_param_id not in self.parameters or target_param_id not in self.parameters:
            raise KeyError("Both source_param_id and target_param_id must exist in registered parameters.")

        paths: List[List[str]] = []

        def _dfs(curr: str, path: List[str], seen: Set[str]) -> None:
            if len(path) - 1 > max_depth:
                return
            if curr == target_param_id and len(path) > 1:
                paths.append(list(path))
                return
            for edge in self._outgoing.get(curr, []):
                nxt = edge.target_param_id
                if nxt not in seen:
                    seen.add(nxt)
                    path.append(nxt)
                    _dfs(nxt, path, seen)
                    path.pop()
                    seen.remove(nxt)

        _dfs(source_param_id, [source_param_id], {source_param_id})
        return paths

    def upstream_precursors(
        self,
        parameter_id: str,
        max_hops: int = 3,
        hazard: Optional[str] = None,
    ) -> List[Dict[str, object]]:
        if parameter_id not in self.parameters:
            raise KeyError(f"Unknown parameter_id: {parameter_id}")

        visited: Dict[str, int] = {parameter_id: 0}
        queue: deque[Tuple[str, int]] = deque([(parameter_id, 0)])
        records: List[Dict[str, object]] = []

        while queue:
            curr_id, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for edge in self._incoming.get(curr_id, []):
                if hazard and hazard not in edge.hazard_scope:
                    continue
                src = edge.source_param_id
                next_depth = depth + 1
                records.append(
                    {
                        "hop_distance": next_depth,
                        "source_param_id": src,
                        "source_name": self.parameters[src]["name"],
                        "target_param_id": curr_id,
                        "interaction_type": edge.interaction_type,
                        "physical_mechanism": edge.physical_mechanism,
                        "equation_id": edge.equation_id,
                        "characteristic_lag": edge.characteristic_lag,
                    }
                )
                if src not in visited or next_depth < visited[src]:
                    visited[src] = next_depth
                    queue.append((src, next_depth))
        return records

    def subgraph_for_hazard(self, hazard: str, priority_only: bool = False) -> Dict[str, object]:
        filtered_edges = [
            e for e in self.edges
            if hazard in e.hazard_scope
            and (
                not priority_only
                or (
                    self.parameters[e.source_param_id]["priority_tier"] == "priority_40"
                    and self.parameters[e.target_param_id]["priority_tier"] == "priority_40"
                )
            )
        ]
        active_node_ids = sorted(
            {e.source_param_id for e in filtered_edges} | {e.target_param_id for e in filtered_edges}
        )
        return {
            "hazard": hazard,
            "priority_only": priority_only,
            "node_count": len(active_node_ids),
            "edge_count": len(filtered_edges),
            "nodes": [self.parameters[pid] for pid in active_node_ids],
            "edges": [
                {
                    "dependency_id": e.dependency_id,
                    "source_param_id": e.source_param_id,
                    "target_param_id": e.target_param_id,
                    "interaction_type": e.interaction_type,
                    "physical_mechanism": e.physical_mechanism,
                    "regime_condition": e.regime_condition,
                    "equation_id": e.equation_id,
                    "characteristic_lag": e.characteristic_lag,
                }
                for e in filtered_edges
            ],
        }

    def build_agent_knowledge_card(self, parameter_id: str) -> Dict[str, object]:
        if parameter_id not in self.parameters:
            raise KeyError(f"Unknown parameter_id: {parameter_id}")
        meta = self.parameters[parameter_id]
        in_edges = self._incoming.get(parameter_id, [])
        out_edges = self._outgoing.get(parameter_id, [])
        eq_ids = sorted({e.equation_id for e in (in_edges + out_edges) if e.equation_id})
        return {
            "parameter": meta,
            "direct_drivers": [
                {
                    "parameter_id": e.source_param_id,
                    "name": self.parameters[e.source_param_id]["name"],
                    "mechanism": e.physical_mechanism,
                    "condition": e.regime_condition,
                    "lag": e.characteristic_lag,
                    "equation_id": e.equation_id,
                }
                for e in in_edges
            ],
            "direct_effects": [
                {
                    "parameter_id": e.target_param_id,
                    "name": self.parameters[e.target_param_id]["name"],
                    "mechanism": e.physical_mechanism,
                    "condition": e.regime_condition,
                    "lag": e.characteristic_lag,
                    "equation_id": e.equation_id,
                }
                for e in out_edges
            ],
            "governing_equations": [self.equations[eid] for eid in eq_ids if eid in self.equations],
        }

    def to_adjacency_index(self) -> Tuple[List[str], List[Tuple[int, int]]]:
        ordered_ids = sorted(self.parameters.keys())
        id_to_idx = {pid: i for i, pid in enumerate(ordered_ids)}
        edge_pairs = [(id_to_idx[e.source_param_id], id_to_idx[e.target_param_id]) for e in self.edges]
        return ordered_ids, edge_pairs

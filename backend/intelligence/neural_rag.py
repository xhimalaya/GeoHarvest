"""Neural Graph-RAG Retriever for Environmental Parameter Effect Nodes.

Combines:
1. Dense vector semantic retrieval (384-dim subword + scientific concept projection,
   with optional live Ollama `/api/embed` and Qdrant vector store synchronization).
2. Multi-hop directed causal graph expansion over `PhysicalDependencyGraph` so every
   retrieved target phenomenon carries its upstream physical precursors, governing
   equations, and OGC WMS / gridded climate spatial bindings.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
from sqlalchemy.orm import Session

from backend.ai.config import PROVIDER_SPECS, ai_config
from backend.ai.providers.ollama import candidate_ollama_urls
from backend.core.vector.qdrant_service import DEFAULT_VECTOR_SIZE, qdrant_service
from backend.intelligence.catalog_seed import (
    EDGE_POLARITY_MAP,
    PARAMETER_SPATIAL_BINDINGS,
    ensure_intelligence_knowledge_graph,
)
from research.third_pole.physics.dependency_graph import PhysicalDependencyGraph

logger = logging.getLogger("geoharvest.intelligence.neural_rag")

COLLECTION_NEURAL_RAG_NODES = "neural_rag_parameter_nodes"
_TOKEN_RE = re.compile(r"[a-z0-9_]+")


# Domain synonym expansion groups so semantic embedding captures meteorological/cryospheric synonyms
_CONCEPT_CLUSTERS: Dict[str, Tuple[str, ...]] = {
    "snowfall": ("snowfall", "snow", "blizzard", "flurry", "accumulation", "fresh_snow", "solid_precip", "winter_storm"),
    "snowmelt": ("snowmelt", "melt", "ablation", "thaw", "meltwater", "glacier_melt"),
    "flash_flood": ("flash_flood", "flood", "cloudburst", "runoff", "inundation", "surge", "debris_flow"),
    "temperature": ("temperature", "temp", "air_temperature", "thermal", "freezing", "cold", "heat", "ta"),
    "lst": ("lst", "land_surface_temperature", "skin_temperature", "ground_temperature", "surface_temp", "frozen_ground"),
    "humidity": ("humidity", "rh", "moisture", "vapour", "vapor", "damp", "saturation", "dewpoint", "wetbulb"),
    "airflow": ("airflow", "wind", "advection", "transport", "uplift", "circulation", "breeze", "gust", "jet"),
    "terrain": ("terrain", "elevation", "dem", "dsm", "topography", "orography", "slope", "aspect", "altitude", "mountain"),
    "pressure": ("pressure", "barometric", "hpa", "isobaric", "density"),
    "precipitation": ("precipitation", "precip", "rain", "rainfall", "condensation", "moisture_supply"),
    "cloud": ("cloud", "overcast", "cloud_cover", "nebula", "longwave"),
    "radiation": ("radiation", "shortwave", "solar", "irradiance", "sunlight", "insolation"),
    "albedo": ("albedo", "snow_cover", "ndsi", "snowpack", "cryosphere"),
    "soil": ("soil", "soil_moisture", "infiltration", "saturation", "permeability"),
}


def _feature_hash_add(vec: np.ndarray, key: str, weight: float) -> None:
    """Signed CountSketch random projection into 384-dim continuous embedding space."""
    digest = hashlib.blake2b(key.encode("utf-8"), digest_size=16).digest()
    for offset in (0, 4, 8, 12):
        word = int.from_bytes(digest[offset : offset + 4], "little")
        idx = word % DEFAULT_VECTOR_SIZE
        sign = 1.0 if (word & 0x80000000) else -1.0
        vec[idx] += sign * weight


def compute_semantic_projection_embedding(text: str) -> List[float]:
    """Compute a 384-dim L2-normalized subword trigram + scientific concept embedding.

    Unlike raw SHA-256 document hashing, signed CountSketch projections over tokens,
    character 3/4-grams, and domain concept clusters preserve genuine inner-product
    cosine similarity across synonyms, morphological variants, and partial phrases.
    """
    clean = (text or "").lower()
    tokens = _TOKEN_RE.findall(clean)
    vec = np.zeros(DEFAULT_VECTOR_SIZE, dtype=np.float32)

    if not tokens:
        vec[0] = 1.0
        return vec.tolist()

    # 1. Word unigrams & bigrams
    for i, tok in enumerate(tokens):
        _feature_hash_add(vec, f"w:{tok}", 1.4)
        if len(tok) >= 3:
            padded = f"<{tok}>"
            for k in range(len(padded) - 2):
                _feature_hash_add(vec, f"c3:{padded[k:k+3]}", 0.35)
            for k in range(len(padded) - 3):
                _feature_hash_add(vec, f"c4:{padded[k:k+4]}", 0.25)
        if i + 1 < len(tokens):
            _feature_hash_add(vec, f"bi:{tok}_{tokens[i+1]}", 0.9)

    # 2. Domain scientific concept cluster activation
    joined = " " + " ".join(tokens) + " "
    token_set = set(tokens)
    for concept_id, phrases in _CONCEPT_CLUSTERS.items():
        hits = 0
        for ph in phrases:
            ph_space = ph.replace("_", " ")
            if ph in token_set or f" {ph_space} " in joined:
                hits += 1
        if hits > 0:
            _feature_hash_add(vec, f"concept:{concept_id}", 2.4 * (1.0 + 0.25 * min(hits, 4)))

    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    else:
        vec[0] = 1.0
    return [float(x) for x in vec]


class NeuralParameterRAG:
    """Graph-RAG agent indexing environmental parameter nodes, effects, and spatial WMS bindings."""

    def __init__(self) -> None:
        self._cached_signature: Optional[str] = None
        self._node_cards: Dict[str, Dict[str, Any]] = {}
        self._node_ids: List[str] = []
        self._matrix: Optional[np.ndarray] = None
        self._qdrant_synced: bool = False

    @staticmethod
    def _card_to_embedding_text(card: Dict[str, Any]) -> str:
        param = card["parameter"]
        pid = param["parameter_id"]
        binding = PARAMETER_SPATIAL_BINDINGS.get(pid) or {}
        aliases = ", ".join(binding.get("aliases") or [])
        drivers = "; ".join(f"{d['name']} ({d['mechanism']})" for d in card.get("direct_drivers") or [])
        effects = "; ".join(f"{e['name']} ({e['mechanism']})" for e in card.get("direct_effects") or [])
        eqs = "; ".join(f"{eq['name']}: {eq['physical_interpretation']}" for eq in card.get("governing_equations") or [])
        hazards = ", ".join(param.get("applicable_hazards") or [])
        return (
            f"Parameter {pid} {param['name']} ({param['symbol']}, family {param['family']}, unit {param['unit']}). "
            f"Aliases: {aliases}. Hazards: {hazards}. Method: {param['calculation_method']} "
            f"Upstream drivers: {drivers}. Downstream effects: {effects}. Equations: {eqs}."
        )

    def _sync_qdrant_if_online(self, cards: Dict[str, Dict[str, Any]], vectors: Dict[str, List[float]]) -> bool:
        """Upsert parameter node embeddings into Qdrant when the Qdrant container is reachable."""
        if not qdrant_service.is_available():
            return False
        try:
            client = qdrant_service.get_client()
            from qdrant_client.http import models as qmodels

            existing = {c.name for c in client.get_collections().collections}
            if COLLECTION_NEURAL_RAG_NODES not in existing:
                client.create_collection(
                    collection_name=COLLECTION_NEURAL_RAG_NODES,
                    vectors_config=qmodels.VectorParams(
                        size=DEFAULT_VECTOR_SIZE,
                        distance=qmodels.Distance.COSINE,
                    ),
                )
            points = []
            for idx, (pid, card) in enumerate(sorted(cards.items()), start=1):
                param = card["parameter"]
                points.append(
                    qmodels.PointStruct(
                        id=idx,
                        vector=vectors[pid],
                        payload={
                            "parameter_id": pid,
                            "name": param["name"],
                            "family": param["family"],
                            "unit": param["unit"],
                            "applicable_hazards": param.get("applicable_hazards") or [],
                        },
                    )
                )
            if points:
                client.upsert(collection_name=COLLECTION_NEURAL_RAG_NODES, points=points)
            return True
        except Exception as exc:
            logger.debug("Qdrant Neural RAG sync skipped: %s", exc)
            return False

    async def try_ollama_embedding(self, text: str, timeout: float = 1.5) -> Optional[List[float]]:
        """Optionally query Ollama `/api/embed` when a dedicated embedding model is configured."""
        cfg = ai_config.get_provider_config("ollama")
        models = cfg.get("available_models") or []
        embed_model = next(
            (m for m in models if any(k in m.lower() for k in ("embed", "minilm", "bge", "nomic", "e5"))),
            None,
        )
        if not embed_model:
            return None
        base_url = cfg.get("base_url") or PROVIDER_SPECS["ollama"]["default_base_url"]
        for cand in candidate_ollama_urls(base_url):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(f"{cand}/api/embed", json={"model": embed_model, "input": text})
                    if resp.status_code == 200:
                        embs = resp.json().get("embeddings") or []
                        if embs and isinstance(embs[0], list) and len(embs[0]) > 0:
                            arr = np.asarray(embs[0], dtype=np.float32)
                            norm = float(np.linalg.norm(arr))
                            if norm > 1e-8:
                                arr /= norm
                            return arr.tolist()
            except Exception:
                continue
        return None

    def ensure_index(self, db: Session) -> PhysicalDependencyGraph:
        """Ensure DB causal graph is seeded and Neural RAG tensor/Qdrant index is up to date."""
        ensure_intelligence_knowledge_graph(db)
        graph = PhysicalDependencyGraph.from_db(db)
        sig = f"{len(graph.parameters)}:{len(graph.edges)}:{','.join(sorted(graph.parameters.keys()))}"

        if sig == self._cached_signature and self._matrix is not None:
            return graph

        cards: Dict[str, Dict[str, Any]] = {}
        vectors: Dict[str, List[float]] = {}
        ordered_ids = sorted(graph.parameters.keys())

        for pid in ordered_ids:
            card = graph.build_agent_knowledge_card(pid)
            binding = PARAMETER_SPATIAL_BINDINGS.get(pid) or {}
            card["spatial_binding"] = binding
            cards[pid] = card
            vectors[pid] = compute_semantic_projection_embedding(self._card_to_embedding_text(card))

        self._node_ids = ordered_ids
        self._node_cards = cards
        self._matrix = np.asarray([vectors[pid] for pid in ordered_ids], dtype=np.float32)
        self._qdrant_synced = self._sync_qdrant_if_online(cards, vectors)
        self._cached_signature = sig
        return graph

    @staticmethod
    def infer_target_parameter(prompt: str, graph: PhysicalDependencyGraph, scores: Dict[str, float]) -> str:
        """Identify the primary phenomenon/target node requested by the user."""
        low = (prompt or "").lower()
        if any(k in low for k in ("flash flood", "flood", "cloudburst", "runoff", "inundation", "debris flow")):
            if "P_FLASHFLOOD" in graph.parameters:
                return "P_FLASHFLOOD"
        if any(k in low for k in ("snowmelt", "snow melt", "glacial melt", "ablation", "melt rate", "thaw")):
            if "P_SNOWMELT" in graph.parameters:
                return "P_SNOWMELT"
        if any(k in low for k in ("snowfall", "snow fall", "how much snow", "fresh snow", "blizzard", "snow forecast", "snow accumulation", "snow")):
            if "P_SNOWFALL" in graph.parameters:
                return "P_SNOWFALL"
        if re.search(r"\b(?:lst|land surface temperature|skin temperature)\b", low) and not any(
            k in low for k in ("snow", "flood", "melt")
        ):
            if "P_LST" in graph.parameters:
                return "P_LST"

        # Otherwise pick highest-scoring target node, or highest overall node
        target_candidates = [
            pid for pid in graph.parameters if (PARAMETER_SPATIAL_BINDINGS.get(pid) or {}).get("is_target")
        ]
        if target_candidates:
            best_target = max(target_candidates, key=lambda pid: scores.get(pid, -1.0))
            if scores.get(best_target, 0.0) > 0.08:
                return best_target
        if scores:
            return max(scores.keys(), key=lambda pid: scores[pid])
        return "P_SNOWFALL" if "P_SNOWFALL" in graph.parameters else next(iter(graph.parameters.keys()))

    def retrieve_subgraph(
        self,
        prompt: str,
        db: Session,
        explicit_target_id: Optional[str] = None,
        top_k: int = 8,
        max_hops: int = 3,
    ) -> Dict[str, Any]:
        """Execute 2-stage Neural Graph-RAG: vector similarity search + multi-hop causal precursor expansion."""
        graph = self.ensure_index(db)
        q_vec = np.asarray(compute_semantic_projection_embedding(prompt), dtype=np.float32)

        assert self._matrix is not None
        raw_sims = (self._matrix @ q_vec).tolist()
        scores: Dict[str, float] = {}
        low_prompt = (prompt or "").lower()

        for pid, sim in zip(self._node_ids, raw_sims):
            bonus = 0.0
            meta = graph.parameters[pid]
            binding = PARAMETER_SPATIAL_BINDINGS.get(pid) or {}
            # Exact mention boost for parameter ID, symbol, or domain alias
            if pid.lower() in low_prompt or meta["name"].lower() in low_prompt:
                bonus += 0.35
            for alias in binding.get("aliases") or []:
                if re.search(r"\b" + re.escape(alias.lower()) + r"\b", low_prompt):
                    bonus += 0.28
                    break
            scores[pid] = round(float(max(0.0, min(1.0, sim + bonus))), 4)

        # Also query Qdrant if online to verify/blend vector store hits
        qdrant_used = False
        if self._qdrant_synced and qdrant_service.is_available():
            try:
                client = qdrant_service.get_client()
                if hasattr(client, "query_points"):
                    res = client.query_points(
                        collection_name=COLLECTION_NEURAL_RAG_NODES,
                        query=q_vec.tolist(),
                        limit=min(top_k, len(self._node_ids)),
                    )
                    points = getattr(res, "points", []) or []
                    for pt in points:
                        p_id = (pt.payload or {}).get("parameter_id")
                        if p_id in scores:
                            scores[p_id] = round(0.5 * scores[p_id] + 0.5 * max(0.0, float(pt.score)), 4)
                    qdrant_used = True
            except Exception as exc:
                logger.debug("Qdrant query fallback to local tensor index: %s", exc)

        target_id = (
            explicit_target_id
            if (explicit_target_id and explicit_target_id in graph.parameters)
            else self.infer_target_parameter(prompt, graph, scores)
        )
        target_binding = PARAMETER_SPATIAL_BINDINGS.get(target_id) or {}
        hazard_filter = target_binding.get("hazard")
        if hazard_filter == "snowmelt":
            # Snowmelt edges in seed graph carry "snowmelt" in hazard_scope
            hazard_scope_key: Optional[str] = "snowmelt"
        elif hazard_filter in ("snowfall", "flash_flood"):
            hazard_scope_key = hazard_filter
        else:
            hazard_scope_key = None

        # Stage 2: Causal Graph Multi-Hop Precursor Traversal
        precursor_records = graph.upstream_precursors(
            parameter_id=target_id,
            max_hops=max_hops,
            hazard=hazard_scope_key,
        )
        if not precursor_records and hazard_scope_key is not None:
            precursor_records = graph.upstream_precursors(parameter_id=target_id, max_hops=max_hops, hazard=None)

        hop_map: Dict[str, int] = {target_id: 0}
        for rec in precursor_records:
            src_id = str(rec["source_param_id"])
            hop = int(rec["hop_distance"])
            if src_id not in hop_map or hop < hop_map[src_id]:
                hop_map[src_id] = hop

        # Include top semantic hits that are causally connected or explicitly mentioned by user
        ranked_semantic = sorted(scores.keys(), key=lambda k: scores[k], reverse=True)
        candidate_ids = set(hop_map.keys())
        for pid in ranked_semantic[:top_k]:
            if scores[pid] >= 0.28:
                candidate_ids.add(pid)
                hop_map.setdefault(pid, 1)

        ordered_candidates = sorted(
            candidate_ids,
            key=lambda pid: (0 if pid == target_id else 1, hop_map.get(pid, 9), -scores.get(pid, 0.0), pid),
        )

        # Induced subgraph edges & governing equations
        subgraph_edges: List[Dict[str, Any]] = []
        eq_ids = set()
        for e in graph.edges:
            if e.source_param_id in candidate_ids and e.target_param_id in candidate_ids:
                if hazard_scope_key and e.hazard_scope and hazard_scope_key not in e.hazard_scope:
                    # Keep structurallapse/psychrometric edges whenever both endpoints are active
                    if e.target_param_id == target_id:
                        continue
                if e.equation_id:
                    eq_ids.add(e.equation_id)
                subgraph_edges.append(
                    {
                        "dependency_id": e.dependency_id,
                        "source_param_id": e.source_param_id,
                        "target_param_id": e.target_param_id,
                        "interaction_type": e.interaction_type,
                        "physical_mechanism": e.physical_mechanism,
                        "regime_condition": e.regime_condition,
                        "equation_id": e.equation_id,
                        "characteristic_lag": e.characteristic_lag,
                        "polarity": EDGE_POLARITY_MAP.get(e.dependency_id, 0.65),
                    }
                )

        candidate_nodes: List[Dict[str, Any]] = []
        for pid in ordered_candidates:
            card = self._node_cards[pid]
            meta = card["parameter"]
            binding = card.get("spatial_binding") or {}
            wms_cfg = binding.get("wms")
            candidate_nodes.append(
                {
                    "parameter_id": pid,
                    "name": meta["name"],
                    "symbol": meta["symbol"],
                    "family": meta["family"],
                    "unit": meta["unit"],
                    "valid_min": meta["valid_min"],
                    "valid_max": meta["valid_max"],
                    "calculation_method": meta["calculation_method"],
                    "is_target": pid == target_id,
                    "causal_hop": hop_map.get(pid, 1),
                    "rag_score": scores.get(pid, 0.0),
                    "has_wms_source": wms_cfg is not None,
                    "wms_layer": wms_cfg.get("layer") if wms_cfg else None,
                    "wms_url": wms_cfg.get("url") if wms_cfg else None,
                    "climate_variable": binding.get("climate_var"),
                    "legend": binding.get("legend"),
                }
            )

        equations = [graph.equations[eid] for eid in sorted(eq_ids) if eid in graph.equations]

        return {
            "target_parameter_id": target_id,
            "target_parameter": graph.parameters[target_id],
            "hazard": hazard_filter or "multi_parameter_effect",
            "vector_backend": "qdrant+tensor_384d" if qdrant_used else "local_tensor_384d",
            "candidate_nodes": candidate_nodes,
            "candidate_edges": subgraph_edges,
            "governing_equations": equations,
            "rag_scores": {pid: scores[pid] for pid in ordered_candidates},
        }


neural_parameter_rag = NeuralParameterRAG()

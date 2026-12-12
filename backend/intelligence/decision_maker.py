"""Ollama LLM Decision Maker for Neural RAG Parameter Node Selection.

Uses local Ollama (`/api/chat` with structured JSON output) as the primary
scientific decision maker to:
1. Resolve target date, region/AOI, and target phenomenon from user queries.
2. Select the active subset of Neural RAG parameter nodes that govern the
   phenomenon on that date (e.g., humidity, air temp, LST, airflow, terrain,
   pressure, precipitation, cloud cover for snowfall).
3. Assign regime-aware prior importance weights and physical effect rationales.
4. Enforce causal topological closure so the downstream PyTorch GNN has every
   required intermediate equation input, with deterministic Graph-RAG fallback
   when Ollama is offline.
"""

from __future__ import annotations

import datetime
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from shapely.geometry import box, mapping, shape

from backend.ai.config import PROVIDER_SPECS, ai_config
from backend.ai.providers.ollama import candidate_ollama_urls
from backend.app.dependencies.config import settings

logger = logging.getLogger("geoharvest.intelligence.decision_maker")


# Named regional presets (WGS84 [min_lon, min_lat, max_lon, max_lat]) when user names a region in text
NAMED_REGION_BBOXES: Dict[str, Tuple[str, List[float]]] = {
    "ladakh": ("Ladakh (Leh & Kargil)", [75.80, 32.80, 79.20, 35.10]),
    "leh": ("Leh Valley & Khardung La", [77.15, 33.90, 77.95, 34.45]),
    "kargil": ("Kargil & Suru Valley", [75.75, 34.15, 76.50, 34.75]),
    "drass": ("Drass Sector", [75.50, 34.25, 76.05, 34.60]),
    "zanskar": ("Zanskar Basin", [76.50, 33.10, 77.35, 33.85]),
    "nubra": ("Nubra & Shyok Valley", [77.15, 34.45, 78.10, 35.10]),
    "siachen": ("Siachen Karakoram", [76.70, 35.05, 77.45, 35.65]),
    "pangong": ("Pangong Tso Basin", [78.30, 33.60, 79.15, 34.10]),
    "kashmir": ("Kashmir & Pir Panjal", [74.10, 33.50, 75.60, 34.60]),
    "srinagar": ("Srinagar Basin", [74.60, 33.95, 75.05, 34.25]),
    "manali": ("Manali & Rohtang Pass", [76.95, 32.10, 77.45, 32.50]),
    "himachal": ("Himachal Himalaya", [76.20, 31.40, 78.60, 33.10]),
    "uttarakhand": ("Garhwal & Kumaon Himalaya", [78.40, 29.80, 80.80, 31.30]),
    "sikkim": ("Sikkim Himalaya", [88.05, 27.10, 88.92, 28.12]),
}

DEFAULT_STUDY_REGION = ("Ladakh (Leh & Zanskar Escarpment)", [76.80, 33.75, 78.20, 34.65])

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def parse_target_date_from_prompt(prompt: str, explicit_date: Optional[str] = None) -> str:
    """Extract target ISO date (`YYYY-MM-DD`) from user prompt or explicit override."""
    today = datetime.date.today()
    if explicit_date:
        try:
            return datetime.date.fromisoformat(str(explicit_date).strip()[:10]).isoformat()
        except ValueError:
            pass

    text = (prompt or "").strip()
    low = text.lower()

    # 1. Explicit ISO YYYY-MM-DD or YYYY/MM/DD
    m_iso = re.search(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])\b", text)
    if m_iso:
        try:
            return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        except ValueError:
            pass

    # 2. Natural date: "15 December 2026" or "Dec 15, 2026" or "15th Dec"
    m_dmy = re.search(
        r"\b(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\s+([a-zA-Z]{3,9})(?:[\s,]+(20\d{2}))?\b",
        low,
    )
    if m_dmy and m_dmy.group(2) in _MONTHS:
        yr = int(m_dmy.group(3)) if m_dmy.group(3) else today.year
        try:
            return datetime.date(yr, _MONTHS[m_dmy.group(2)], int(m_dmy.group(1))).isoformat()
        except ValueError:
            pass

    m_mdy = re.search(
        r"\b([a-zA-Z]{3,9})\s+(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?(?:[\s,]+(20\d{2}))?\b",
        low,
    )
    if m_mdy and m_mdy.group(1) in _MONTHS:
        yr = int(m_mdy.group(3)) if m_mdy.group(3) else today.year
        try:
            return datetime.date(yr, _MONTHS[m_mdy.group(1)], int(m_mdy.group(2))).isoformat()
        except ValueError:
            pass

    # 3. Relative expressions
    if "day after tomorrow" in low:
        return (today + datetime.timedelta(days=2)).isoformat()
    if "tomorrow" in low:
        return (today + datetime.timedelta(days=1)).isoformat()
    if "yesterday" in low:
        return (today - datetime.timedelta(days=1)).isoformat()
    if "next week" in low:
        return (today + datetime.timedelta(days=7)).isoformat()
    m_in_days = re.search(r"\bin\s+(\d{1,2})\s+days?\b", low)
    if m_in_days:
        return (today + datetime.timedelta(days=int(m_in_days.group(1)))).isoformat()

    return today.isoformat()


def resolve_region_from_prompt(
    prompt: str,
    explicit_aoi: Optional[Dict[str, Any]] = None,
    explicit_bbox: Optional[List[float]] = None,
    aois_dir: Optional[Path] = None,
) -> Tuple[str, List[float], Dict[str, Any]]:
    """Resolve `(region_label, [minx, miny, maxx, maxy], geojson_geometry)` from explicit inputs or prompt."""
    if explicit_aoi:
        geom_raw = explicit_aoi.get("geometry") if explicit_aoi.get("type") == "Feature" else explicit_aoi
        if explicit_aoi.get("type") == "FeatureCollection" and explicit_aoi.get("features"):
            geom_raw = explicit_aoi["features"][0]["geometry"]
        shp = shape(geom_raw)
        minx, miny, maxx, maxy = shp.bounds
        return "Custom AOI Polygon", [float(minx), float(miny), float(maxx), float(maxy)], dict(mapping(shp))

    if explicit_bbox and len(explicit_bbox) == 4:
        minx, miny, maxx, maxy = [float(v) for v in explicit_bbox]
        poly = box(minx, miny, maxx, maxy)
        return "Custom Bounding Box", [minx, miny, maxx, maxy], dict(mapping(poly))

    low = (prompt or "").lower()

    # Check saved AOIs by name if mentioned in prompt
    target_aoi_dir = aois_dir or settings.aois_dir
    if target_aoi_dir and target_aoi_dir.exists():
        for gpath in sorted(target_aoi_dir.glob("*.geojson")):
            try:
                doc = json.loads(gpath.read_text(encoding="utf-8"))
                feat = doc["features"][0] if doc.get("type") == "FeatureCollection" and doc.get("features") else doc
                props = feat.get("properties") or {}
                name = str(props.get("name") or gpath.stem).strip()
                if name and len(name) >= 3 and name.lower() in low:
                    shp = shape(feat.get("geometry") or feat)
                    minx, miny, maxx, maxy = shp.bounds
                    return f"Saved AOI: {name}", [float(minx), float(miny), float(maxx), float(maxy)], dict(mapping(shp))
            except Exception:
                continue

    # Check named mountain / Himalayan regions
    for key, (label, bounds) in NAMED_REGION_BBOXES.items():
        if re.search(r"\b" + re.escape(key) + r"\b", low):
            poly = box(*bounds)
            return label, list(bounds), dict(mapping(poly))

    label, bounds = DEFAULT_STUDY_REGION
    poly = box(*bounds)
    return label, list(bounds), dict(mapping(poly))


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Safely parse JSON object from raw LLM text (handling optional markdown fences)."""
    cleaned = (raw_text or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


class OllamaDecisionMaker:
    """Queries Ollama LLM to decide active Neural RAG causal nodes, weights, and reasoning."""

    async def _query_ollama_json(
        self,
        prompt: str,
        rag_bundle: Dict[str, Any],
        target_date: str,
        region_label: str,
        requested_model: Optional[str] = None,
        timeout: float = 28.0,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        cfg = ai_config.get_provider_config("ollama")
        base_url = cfg.get("base_url") or PROVIDER_SPECS["ollama"]["default_base_url"]

        # Quick reachability probe (1.2s) so offline environments never stall
        reachable_url: Optional[str] = None
        discovered_models: List[str] = []
        for cand in candidate_ollama_urls(base_url):
            try:
                async with httpx.AsyncClient(timeout=1.2) as client:
                    r = await client.get(f"{cand}/api/tags")
                    if r.status_code == 200:
                        data = r.json()
                        discovered_models = [
                            m["name"] for m in (data.get("models") or []) if isinstance(m, dict) and m.get("name")
                        ]
                        if discovered_models:
                            reachable_url = cand
                            break
            except Exception:
                continue

        if not reachable_url or not discovered_models:
            return None, None

        model = (requested_model or "").strip()
        if not model or model not in discovered_models:
            default_cfg_model = (cfg.get("default_model") or "").strip()
            model = default_cfg_model if default_cfg_model in discovered_models else discovered_models[0]

        nodes_brief = [
            f"{n['parameter_id']}({n['name']},rag={n['rag_score']:.2f})"
            for n in rag_bundle["candidate_nodes"]
        ]
        edges_brief = [
            f"{e['source_param_id']}->{e['target_param_id']}[{e['interaction_type']}]"
            for e in rag_bundle["candidate_edges"][:14]
        ]

        sys_msg = (
            "You are GeoHarvest's GNN & Neural RAG Decision Maker. "
            "Select the causal parameter nodes governing the requested phenomenon and reply with JSON ONLY:\n"
            '{"target_parameter_id":"P_SNOWFALL","selected_node_ids":["P_SNOWFALL","P_TEMP2M","P_RH2M","P_LST","P_WIND10M","P_DEM","P_PRESS","P_PRECIP"],'
            '"node_weights":{"P_RH2M":1.2,"P_LST":1.1},"reasoning":"short scientific rationale"}\n'
            "Weights must be floats in [0.3, 1.8]."
        )
        user_msg = (
            f"Query: {prompt}\nDate: {target_date} | Region: {region_label} | Target: {rag_bundle['target_parameter_id']}\n"
            f"Nodes: {', '.join(nodes_brief)}\n"
            f"Edges: {', '.join(edges_brief)}"
        )

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": user_msg},
            ],
            "format": "json",
            "stream": False,
            "options": {"temperature": 0.1, "num_predict": 240},
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{reachable_url}/api/chat", json=payload)
                if resp.status_code == 200:
                    content = ((resp.json().get("message") or {}).get("content") or "").strip()
                    parsed = _extract_json_object(content)
                    if parsed:
                        return parsed, model
        except Exception as exc:
            logger.warning("Ollama decision maker timed out or failed (%s); falling back to Graph-RAG.", exc)

        return None, model

    async def decide(
        self,
        prompt: str,
        rag_bundle: Dict[str, Any],
        explicit_date: Optional[str] = None,
        explicit_aoi: Optional[Dict[str, Any]] = None,
        explicit_bbox: Optional[List[float]] = None,
        ollama_model: Optional[str] = None,
        use_ollama: bool = True,
        ollama_timeout: float = 28.0,
    ) -> Dict[str, Any]:
        """Produce a validated, causally closed parameter decision plan for the GNN + WMS engine."""
        target_date = parse_target_date_from_prompt(prompt, explicit_date=explicit_date)
        region_label, bbox, geometry = resolve_region_from_prompt(
            prompt,
            explicit_aoi=explicit_aoi,
            explicit_bbox=explicit_bbox,
        )

        candidate_map = {n["parameter_id"]: n for n in rag_bundle["candidate_nodes"]}
        default_target = rag_bundle["target_parameter_id"]

        llm_decision: Optional[Dict[str, Any]] = None
        used_model: Optional[str] = None
        if use_ollama:
            llm_decision, used_model = await self._query_ollama_json(
                prompt=prompt,
                rag_bundle=rag_bundle,
                target_date=target_date,
                region_label=region_label,
                requested_model=ollama_model,
                timeout=ollama_timeout,
            )

        target_id = default_target
        if llm_decision and llm_decision.get("target_parameter_id") in candidate_map:
            cand_t = str(llm_decision["target_parameter_id"])
            # Keep RAG target if LLM mistakenly picked a raw driver instead of the phenomenon node
            if candidate_map[cand_t].get("is_target") or not candidate_map[default_target].get("is_target"):
                target_id = cand_t

        # Base deterministic weights derived from causal hops + RAG semantic relevance
        base_weights: Dict[str, float] = {}
        base_roles: Dict[str, str] = {}
        edge_role_lookup: Dict[str, str] = {}
        for e in rag_bundle["candidate_edges"]:
            src = e["source_param_id"]
            if e["target_param_id"] == target_id or src not in edge_role_lookup:
                edge_role_lookup[src] = e["physical_mechanism"]

        for pid, node in candidate_map.items():
            hop = int(node.get("causal_hop") or 1)
            rag_s = float(node.get("rag_score") or 0.3)
            hop_factor = 1.15 if hop <= 1 else (0.95 if hop == 2 else 0.80)
            base_weights[pid] = round(min(1.8, max(0.35, hop_factor * (0.75 + 0.55 * rag_s))), 3)
            base_roles[pid] = edge_role_lookup.get(pid) or node.get("calculation_method") or "Physical state node"

        selected_ids = set()
        if llm_decision and isinstance(llm_decision.get("selected_node_ids"), list):
            for raw_id in llm_decision["selected_node_ids"]:
                sid = str(raw_id).strip()
                if sid in candidate_map:
                    selected_ids.add(sid)

        # Ensure essential direct causal drivers (hop <= 2) and user-mentioned parameters are included
        for pid, node in candidate_map.items():
            if pid == target_id or int(node.get("causal_hop") or 9) <= 2 or float(node.get("rag_score") or 0.0) >= 0.45:
                selected_ids.add(pid)

        # Topological equation closure: if P_WETBULB or P_MFLUX is active, include its physical inputs
        if "P_WETBULB" in selected_ids:
            for req_id in ("P_TEMP2M", "P_RH2M", "P_PRESS"):
                if req_id in candidate_map:
                    selected_ids.add(req_id)
        if "P_MFLUX" in selected_ids:
            for req_id in ("P_WIND10M", "P_RH2M", "P_DEM", "P_TEMP2M", "P_PRESS"):
                if req_id in candidate_map:
                    selected_ids.add(req_id)

        # Merge Ollama weights and physical role descriptions
        final_weights: Dict[str, float] = {}
        final_roles: Dict[str, str] = {}
        llm_weights = (llm_decision or {}).get("node_weights")
        llm_roles = (llm_decision or {}).get("node_roles")

        for pid in sorted(selected_ids):
            w = base_weights.get(pid, 1.0)
            if isinstance(llm_weights, dict) and pid in llm_weights:
                try:
                    w = float(llm_weights[pid])
                except (TypeError, ValueError):
                    pass
            final_weights[pid] = round(min(2.0, max(0.2, w)), 3)

            role = base_roles.get(pid, "Causal physical driver")
            if isinstance(llm_roles, dict) and isinstance(llm_roles.get(pid), str) and llm_roles[pid].strip():
                role = llm_roles[pid].strip()[:180]
            final_roles[pid] = role

        active_nodes = [
            {
                **candidate_map[pid],
                "is_target": pid == target_id,
                "weight": final_weights[pid],
                "effect_role": final_roles[pid],
            }
            for pid in [n["parameter_id"] for n in rag_bundle["candidate_nodes"] if n["parameter_id"] in selected_ids]
        ]
        active_edges = [
            e
            for e in rag_bundle["candidate_edges"]
            if e["source_param_id"] in selected_ids and e["target_param_id"] in selected_ids
        ]

        driver_names = [n["name"] for n in active_nodes if not n["is_target"]]
        default_reasoning = (
            f"Selected {len(driver_names)} causally coupled parameter nodes ({', '.join(driver_names[:6])}"
            f"{' and others' if len(driver_names) > 6 else ''}) via Neural Graph-RAG over GeoHarvest's "
            f"Third Pole dependency graph to synthesize {candidate_map[target_id]['name']} for {target_date} "
            f"across {region_label}, fusing OGC WMS satellite/DEM tiles with gridded atmospheric fields."
        )
        reasoning = (
            str(llm_decision.get("reasoning")).strip()
            if (llm_decision and isinstance(llm_decision.get("reasoning"), str) and llm_decision["reasoning"].strip())
            else default_reasoning
        )

        return {
            "target_parameter_id": target_id,
            "target_parameter_name": candidate_map[target_id]["name"],
            "target_unit": candidate_map[target_id]["unit"],
            "target_date": target_date,
            "region_label": region_label,
            "bbox": bbox,
            "geometry": geometry,
            "decision_engine": f"ollama:{used_model}" if llm_decision else "graph_rag_physics_planner",
            "ollama_used": llm_decision is not None,
            "ollama_model": used_model,
            "vector_backend": rag_bundle["vector_backend"],
            "reasoning": reasoning,
            "selected_nodes": active_nodes,
            "causal_edges": active_edges,
            "governing_equations": rag_bundle["governing_equations"],
            "node_weights": final_weights,
        }


ollama_decision_maker = OllamaDecisionMaker()

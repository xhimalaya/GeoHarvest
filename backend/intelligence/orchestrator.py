"""Orchestrator for Neural Graph-RAG, Ollama Decision Maker, PyTorch GNN & OGC WMS Sessions."""

from __future__ import annotations

import datetime
import logging
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from shapely.geometry import box, mapping, shape
from sqlalchemy.orm import Session

from backend.ai.models import IntelligenceWmsSession
from backend.app.dependencies.database import engine as db_engine
from backend.intelligence.catalog_seed import PARAMETER_SPATIAL_BINDINGS
from backend.intelligence.decision_maker import ollama_decision_maker
from backend.intelligence.gnn_engine import physics_parameter_gnn
from backend.intelligence.neural_rag import neural_parameter_rag
from backend.intelligence.wms_tile_fusion import hybrid_wms_fusion_engine

logger = logging.getLogger("geoharvest.intelligence.orchestrator")

STANDING_GNN_LAYERS: Dict[str, Dict[str, str]] = {
    "gnn:snowfall_forecast": {
        "target_parameter_id": "P_SNOWFALL",
        "prompt": "Predict snowfall accumulation from temperature, humidity, LST, airflow, terrain elevation, pressure, and precipitation",
        "title": "GNN Multi-Parameter Snowfall Forecast (cm)",
        "abstract": "Physics-Guided PyTorch GNN + Neural RAG synthesis of snowfall accumulation fusing NASA GIBS LST/Snow/Cloud WMS, SRTM/VEDAS DEM WMS, and NWP atmospheric fields.",
    },
    "gnn:snowmelt_rate": {
        "target_parameter_id": "P_SNOWMELT",
        "prompt": "Calculate snowpack radiative and thermal snowmelt rate from solar radiation, snow cover albedo, temperature, and LST",
        "title": "GNN Multi-Parameter Snowmelt Rate (mm/day)",
        "abstract": "Physics-Guided GNN snowpack ablation rate driven by shortwave irradiance, MODIS NDSI snow albedo, 2m air temperature, and MODIS LST.",
    },
    "gnn:flash_flood_risk": {
        "target_parameter_id": "P_FLASHFLOOD",
        "prompt": "Predict flash flood overland runoff susceptibility from precipitation, snowmelt, soil moisture, frozen LST, and terrain slope",
        "title": "GNN Multi-Parameter Flash Flood Runoff Potential (mm/day)",
        "abstract": "Physics-Guided GNN cold-arid Hortonian and saturation-excess overland runoff index combining rain, snowmelt, soil saturation, and terrain slope.",
    },
}


def ensure_intelligence_tables() -> None:
    IntelligenceWmsSession.__table__.create(bind=db_engine, checkfirst=True)


def default_legend_for_parameter(param_id: str) -> Dict[str, Any]:
    binding = PARAMETER_SPATIAL_BINDINGS.get(param_id) or {}
    leg = binding.get("legend")
    if leg:
        return {
            "title": leg["title"],
            "low": float(leg["low"]),
            "high": float(leg["high"]),
            "colors": list(leg["colors"]),
        }
    return {
        "title": f"GNN Parameter Synthesis ({param_id})",
        "low": 0.0,
        "high": 25.0,
        "colors": ["#1e293b", "#0284c7", "#38bdf8", "#ffffff"],
    }


def session_to_plan_dict(row: IntelligenceWmsSession) -> Dict[str, Any]:
    return {
        "session_id": row.id,
        "share_id": row.share_id,
        "target_parameter_id": row.target_parameter_id,
        "target_parameter_name": row.target_parameter_name,
        "target_unit": row.target_unit,
        "target_date": row.target_date,
        "region_label": row.region_label,
        "bbox": list(row.bbox or [76.80, 33.75, 78.20, 34.65]),
        "geometry": row.geometry,
        "clip_to_aoi": bool(row.clip_to_aoi),
        "selected_nodes": list(row.selected_nodes or []),
        "causal_edges": list(row.causal_edges or []),
        "governing_equations": list(row.governing_equations or []),
        "node_weights": dict(row.node_weights or {}),
        "legends": dict(row.legends or {}),
    }


def serialize_session(row: IntelligenceWmsSession) -> Dict[str, Any]:
    bbox = list(row.bbox or [76.80, 33.75, 78.20, 34.65])
    primary_layer = f"gnn:{row.id}"
    wms_service_url = "/api/wms/intelligence/ows"
    sample_getmap_params = urlencode(
        {
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetMap",
            "LAYERS": primary_layer,
            "STYLES": "",
            "SRS": "EPSG:4326",
            "BBOX": ",".join(f"{v:.5f}" for v in bbox),
            "WIDTH": "512",
            "HEIGHT": "512",
            "FORMAT": "image/png",
            "TRANSPARENT": "TRUE",
            "TIME": row.target_date,
        }
    )
    capabilities_url = f"{wms_service_url}?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetCapabilities"

    legends = dict(row.legends or {})
    if "default" not in legends:
        legends["default"] = default_legend_for_parameter(row.target_parameter_id)

    # Enrich each node with its per-node WMS layer ID and live GNN attribution %
    attributions = dict(row.attributions or {})
    nodes_out = []
    for node in row.selected_nodes or []:
        pid = node["parameter_id"]
        node_layer = primary_layer if pid == row.target_parameter_id else f"gnn:{row.id}:{pid}"
        if pid not in legends:
            legends[pid] = default_legend_for_parameter(pid)
        nodes_out.append(
            {
                **node,
                "weight": float((row.node_weights or {}).get(pid, node.get("weight", 1.0))),
                "attribution_pct": attributions.get(pid, 0.0),
                "wms_effect_layer": node_layer,
            }
        )

    return {
        "session_id": row.id,
        "share_id": row.share_id,
        "prompt": row.prompt,
        "target_parameter_id": row.target_parameter_id,
        "target_parameter_name": row.target_parameter_name,
        "target_unit": row.target_unit,
        "target_date": row.target_date,
        "region_label": row.region_label,
        "bbox": bbox,
        "geometry": row.geometry,
        "clip_to_aoi": bool(row.clip_to_aoi),
        "decision_engine": row.decision_engine,
        "ollama_model": row.ollama_model,
        "vector_backend": row.vector_backend,
        "gnn_engine": physics_parameter_gnn.backend_name,
        "reasoning": row.reasoning,
        "selected_nodes": nodes_out,
        "causal_edges": list(row.causal_edges or []),
        "governing_equations": list(row.governing_equations or []),
        "node_weights": dict(row.node_weights or {}),
        "attributions": attributions,
        "diagnostics": dict(row.diagnostics or {}),
        "legends": legends,
        "wms": {
            "service_url": wms_service_url,
            "session_wms_url": f"/api/wms/intelligence/sessions/{row.id}/wms",
            "primary_layer": primary_layer,
            "capabilities_url": capabilities_url,
            "sample_getmap_url": f"{wms_service_url}?{sample_getmap_params}",
            "export_geotiff_url": f"/api/wms/intelligence/sessions/{row.id}/export.tif",
        },
    }


def format_intelligence_chat_markdown(session_payload: Dict[str, Any]) -> str:
    """Format a concise, actionable scientific Markdown response for GeoHarvest AI Chat."""
    target_name = session_payload["target_parameter_name"]
    unit = session_payload["target_unit"]
    t_date = session_payload["target_date"]
    region = session_payload["region_label"]
    engine_label = session_payload["decision_engine"]
    gnn_backend = session_payload["gnn_engine"]
    diag = session_payload.get("diagnostics") or {}
    wms = session_payload["wms"]

    drivers = [n for n in session_payload["selected_nodes"] if not n.get("is_target")]
    drivers_sorted = sorted(drivers, key=lambda n: n.get("attribution_pct", 0.0), reverse=True)

    driver_lines = []
    for n in drivers_sorted[:8]:
        src_badge = f"WMS `{n['wms_layer']}` + NWP" if n.get("wms_layer") else f"NWP `{n.get('climate_variable') or 'derived'}`"
        pct = n.get("attribution_pct", 0.0)
        driver_lines.append(
            f"- **{n['name']}** (`{n['parameter_id']}`, weight `{n['weight']:.2f}`, GNN effect **{pct:.1f}%**) — "
            f"*{src_badge}*: {n.get('effect_role', '')}"
        )

    stats_line = ""
    if diag:
        stats_line = (
            f"\n\n**Regional GNN Synthesis Summary ({t_date} · {region})**\n"
            f"- Mean **{target_name}**: `{diag.get('mean', 0):.2f} {unit}` (Peak: `{diag.get('max', 0):.2f} {unit}`)\n"
            f"- Solid Snow Phase Probability: `{diag.get('mean_snow_phase_prob', 0) * 100:.1f}%` · "
            f"Mean Wet-Bulb: `{diag.get('mean_wet_bulb_c', 0):.1f} °C` · "
            f"Orographic Uplift: `{diag.get('mean_terrain_uplift_ms', 0):.2f} m/s`"
        )

    return (
        f"I’ve synthesized the **{target_name}** layer for **{t_date}** across **{region}** using the "
        f"**Neural Graph-RAG + Decision Maker (`{engine_label}`)** and **Physics-Guided GNN (`{gnn_backend}`)**, "
        f"and opened the **live OGC WMS workspace** on the left.\n\n"
        f"**Decision Maker Reasoning**\n"
        f"> {session_payload['reasoning']}\n\n"
        f"**Selected Neural RAG Parameter Effect Nodes ({len(drivers)} active drivers)**\n"
        + "\n".join(driver_lines)
        + stats_line
        + "\n\n**OGC WMS Endpoints (OpenLayers / QGIS / WMS Studio)**\n"
        f"- **WMS Service**: `{wms['service_url']}` (`LAYERS={wms['primary_layer']}&TIME={t_date}`)\n"
        f"- **GetMap Preview**: `{wms['sample_getmap_url']}`"
    )


class IntelligenceOrchestrator:
    """Coordinates Graph-RAG, Ollama Decision Maker, GNN regional preview, and OGC WMS plan resolution."""

    async def build_standing_plan(
        self,
        layer_name: str,
        db: Session,
        target_date: Optional[str] = None,
        bbox: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        """Build an on-the-fly deterministic GNN plan for standing OGC WMS layers (e.g. `gnn:snowfall_forecast`)."""
        spec = STANDING_GNN_LAYERS.get(layer_name) or STANDING_GNN_LAYERS["gnn:snowfall_forecast"]
        eff_date = target_date or datetime.date.today().isoformat()
        rag = neural_parameter_rag.retrieve_subgraph(
            prompt=spec["prompt"],
            db=db,
            explicit_target_id=spec["target_parameter_id"],
        )
        decision = await ollama_decision_maker.decide(
            prompt=spec["prompt"],
            rag_bundle=rag,
            explicit_date=eff_date,
            explicit_bbox=bbox,
            use_ollama=False,  # Standing tile requests must never block on LLM generation
        )
        t_id = decision["target_parameter_id"]
        return {
            **decision,
            "clip_to_aoi": False,
            "legends": {"default": default_legend_for_parameter(t_id), t_id: default_legend_for_parameter(t_id)},
        }

    async def create_session_from_prompt(
        self,
        prompt: str,
        db: Session,
        session_id: Optional[str] = None,
        target_date: Optional[str] = None,
        aoi_geometry: Optional[Dict[str, Any]] = None,
        bbox: Optional[List[float]] = None,
        target_parameter_id: Optional[str] = None,
        ollama_model: Optional[str] = None,
        use_ollama: bool = True,
        message_id: Optional[int] = None,
    ) -> IntelligenceWmsSession:
        """Execute full Neural RAG -> Ollama Decision Maker -> PyTorch GNN preview -> persist session."""
        ensure_intelligence_tables()
        rag = neural_parameter_rag.retrieve_subgraph(
            prompt=prompt,
            db=db,
            explicit_target_id=target_parameter_id,
        )
        decision = await ollama_decision_maker.decide(
            prompt=prompt,
            rag_bundle=rag,
            explicit_date=target_date,
            explicit_aoi=aoi_geometry,
            explicit_bbox=bbox,
            ollama_model=ollama_model,
            use_ollama=use_ollama,
        )

        t_id = decision["target_parameter_id"]
        default_leg = default_legend_for_parameter(t_id)
        legends: Dict[str, Any] = {"default": default_leg, t_id: default_leg}
        for n in decision["selected_nodes"]:
            pid = n["parameter_id"]
            legends[pid] = default_legend_for_parameter(pid)

        # Fast 48x48 regional GNN evaluation so attributions & summary diagnostics are immediately populated
        eval_res = await hybrid_wms_fusion_engine.evaluate_wms_request(
            plan=decision,
            bbox_parts=decision["bbox"],
            crs="CRS:84",
            version="1.3.0",
            width=48,
            height=48,
        )
        # Adapt default legend upper stretch if predicted peak exceeds default high
        pred_max = float(eval_res["diagnostics"].get("max") or 0.0)
        if t_id in ("P_SNOWFALL", "P_SNOWMELT", "P_FLASHFLOOD") and pred_max > 0.5:
            nice_high = round(max(5.0, pred_max * 1.25), 1)
            legends["default"] = {**default_leg, "high": nice_high}
            legends[t_id] = {**default_leg, "high": nice_high}

        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        sid = session_id or uuid.uuid4().hex[:16]
        row = IntelligenceWmsSession(
            id=sid,
            share_id=uuid.uuid4().hex[:16],
            message_id=message_id,
            prompt=prompt,
            target_parameter_id=t_id,
            target_parameter_name=decision["target_parameter_name"],
            target_unit=decision["target_unit"],
            target_date=decision["target_date"],
            region_label=decision["region_label"],
            bbox=decision["bbox"],
            geometry=decision["geometry"],
            clip_to_aoi=bool(aoi_geometry is not None),
            decision_engine=decision["decision_engine"],
            ollama_model=decision["ollama_model"],
            vector_backend=decision["vector_backend"],
            reasoning=decision["reasoning"],
            selected_nodes=decision["selected_nodes"],
            causal_edges=decision["causal_edges"],
            governing_equations=decision["governing_equations"],
            node_weights=decision["node_weights"],
            attributions=eval_res["attributions"],
            diagnostics={
                **eval_res["diagnostics"],
                "climate_source": eval_res["climate_source"],
                "wms_fused_nodes": eval_res["wms_fused_nodes"],
            },
            legends=legends,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    async def update_session_config(
        self,
        row: IntelligenceWmsSession,
        db: Session,
        target_date: Optional[str] = None,
        geometry: Optional[Dict[str, Any]] = None,
        bbox: Optional[List[float]] = None,
        clip_to_aoi: Optional[bool] = None,
        node_weights: Optional[Dict[str, float]] = None,
        active_node_ids: Optional[List[str]] = None,
        rerun_ollama: bool = False,
        prompt_override: Optional[str] = None,
    ) -> IntelligenceWmsSession:
        """Update AOI, target date, or GNN node weights (or re-run Ollama) and refresh regional diagnostics."""
        if target_date:
            row.target_date = datetime.date.fromisoformat(target_date[:10]).isoformat()

        if geometry is not None:
            geom_raw = geometry.get("geometry") if geometry.get("type") == "Feature" else geometry
            if geometry.get("type") == "FeatureCollection" and geometry.get("features"):
                geom_raw = geometry["features"][0]["geometry"]
            shp = shape(geom_raw)
            if shp.is_empty or shp.area <= 0:
                raise ValueError("AOI polygon must have a non-zero area.")
            minx, miny, maxx, maxy = shp.bounds
            row.geometry = dict(mapping(shp))
            row.bbox = [float(minx), float(miny), float(maxx), float(maxy)]
            row.region_label = "Custom AOI Polygon"
            if clip_to_aoi is None:
                row.clip_to_aoi = True
        elif bbox and len(bbox) == 4:
            minx, miny, maxx, maxy = [float(v) for v in bbox]
            if maxx <= minx or maxy <= miny:
                raise ValueError("Invalid bbox coordinates.")
            row.bbox = [minx, miny, maxx, maxy]
            row.geometry = dict(mapping(box(minx, miny, maxx, maxy)))

        if clip_to_aoi is not None:
            row.clip_to_aoi = bool(clip_to_aoi)

        if rerun_ollama or prompt_override:
            eff_prompt = (prompt_override or row.prompt).strip()
            row.prompt = eff_prompt
            rag = neural_parameter_rag.retrieve_subgraph(prompt=eff_prompt, db=db)
            decision = await ollama_decision_maker.decide(
                prompt=eff_prompt,
                rag_bundle=rag,
                explicit_date=row.target_date,
                explicit_aoi=row.geometry if row.clip_to_aoi else None,
                explicit_bbox=row.bbox,
                use_ollama=True,
            )
            row.target_parameter_id = decision["target_parameter_id"]
            row.target_parameter_name = decision["target_parameter_name"]
            row.target_unit = decision["target_unit"]
            row.decision_engine = decision["decision_engine"]
            row.ollama_model = decision["ollama_model"]
            row.reasoning = decision["reasoning"]
            row.selected_nodes = decision["selected_nodes"]
            row.causal_edges = decision["causal_edges"]
            row.governing_equations = decision["governing_equations"]
            row.node_weights = decision["node_weights"]

        if active_node_ids is not None:
            keep = set(active_node_ids) | {row.target_parameter_id}
            rag = neural_parameter_rag.retrieve_subgraph(
                prompt=row.prompt,
                db=db,
                explicit_target_id=row.target_parameter_id,
            )
            cand_by_id = {n["parameter_id"]: n for n in rag["candidate_nodes"]}
            existing_by_id = {n["parameter_id"]: n for n in (row.selected_nodes or [])}
            rebuilt_nodes = []
            for pid in [n["parameter_id"] for n in rag["candidate_nodes"] if n["parameter_id"] in keep]:
                base_n = existing_by_id.get(pid) or cand_by_id[pid]
                rebuilt_nodes.append(
                    {
                        **base_n,
                        "is_target": pid == row.target_parameter_id,
                        "weight": float((row.node_weights or {}).get(pid, base_n.get("weight", 1.0))),
                        "effect_role": base_n.get("effect_role") or base_n.get("calculation_method", ""),
                    }
                )
            row.selected_nodes = rebuilt_nodes
            row.causal_edges = [
                e for e in rag["candidate_edges"] if e["source_param_id"] in keep and e["target_param_id"] in keep
            ]

        if node_weights:
            updated_w = dict(row.node_weights or {})
            for pid, val in node_weights.items():
                updated_w[pid] = round(min(2.5, max(0.0, float(val))), 3)
            row.node_weights = updated_w
            row.selected_nodes = [
                {**n, "weight": updated_w.get(n["parameter_id"], n.get("weight", 1.0))}
                for n in (row.selected_nodes or [])
            ]

        plan = session_to_plan_dict(row)
        eval_res = await hybrid_wms_fusion_engine.evaluate_wms_request(
            plan=plan,
            bbox_parts=plan["bbox"],
            crs="CRS:84",
            version="1.3.0",
            width=48,
            height=48,
        )
        row.attributions = eval_res["attributions"]
        row.diagnostics = {
            **eval_res["diagnostics"],
            "climate_source": eval_res["climate_source"],
            "wms_fused_nodes": eval_res["wms_fused_nodes"],
        }
        row.updated_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        db.commit()
        db.refresh(row)
        return row

    async def inspect_point(
        self,
        plan: Dict[str, Any],
        lon: float,
        lat: float,
    ) -> Dict[str, Any]:
        """Evaluate exact GNN prediction and every active parameter node's physical value at `(lon, lat)`."""
        eps = 0.02
        pt_bbox = [lon - eps, lat - eps, lon + eps, lat + eps]
        eval_res = await hybrid_wms_fusion_engine.evaluate_wms_request(
            plan=plan,
            bbox_parts=pt_bbox,
            crs="CRS:84",
            version="1.3.0",
            width=5,
            height=5,
        )
        cy, cx = 2, 2
        pred_val = round(float(eval_res["prediction_2d"][cy, cx]), 3)
        node_values = []
        for node in plan["selected_nodes"]:
            pid = node["parameter_id"]
            if pid == plan["target_parameter_id"]:
                val = pred_val
            else:
                grid = eval_res["physical_grids"].get(pid)
                val = round(float(grid[cy, cx]), 3) if grid is not None else None
            node_values.append(
                {
                    "parameter_id": pid,
                    "name": node["name"],
                    "symbol": node.get("symbol", pid),
                    "unit": node["unit"],
                    "is_target": bool(node.get("is_target")),
                    "value": val,
                    "weight": float(plan["node_weights"].get(pid, node.get("weight", 1.0))),
                    "attribution_pct": eval_res["attributions"].get(pid, 0.0),
                    "wms_fused": pid in eval_res["wms_fused_nodes"],
                }
            )
        return {
            "lon": round(lon, 5),
            "lat": round(lat, 5),
            "target_date": plan["target_date"],
            "target_parameter_id": plan["target_parameter_id"],
            "target_parameter_name": plan["target_parameter_name"],
            "target_unit": plan["target_unit"],
            "predicted_value": pred_val,
            "gnn_engine": eval_res["gnn_engine"],
            "climate_source": eval_res["climate_source"],
            "wms_fused_nodes": eval_res["wms_fused_nodes"],
            "diagnostics": eval_res["diagnostics"],
            "parameters": node_values,
        }


intelligence_orchestrator = IntelligenceOrchestrator()

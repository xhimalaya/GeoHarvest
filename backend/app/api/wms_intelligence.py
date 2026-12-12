"""OGC WMS 1.1.1 / 1.3.0 & REST API for the Physics-Guided GNN + Neural RAG Intelligence Layer.

Endpoints:
- `GET  /api/wms/intelligence/ows` (and `/api/wms/intelligence`, `/api/wms/intelligence/sessions/{key}/wms`):
    Standard OGC WMS `GetCapabilities`, `GetMap` (`image/png` & `image/tiff`),
    `GetFeatureInfo` (`application/json`, `text/plain`, `text/html`), and `GetLegendGraphic`.
- `GET  /api/wms/intelligence/graph`:
    Full Neural RAG Causal Parameter Graph, spatial WMS bindings, and PyTorch GNN runtime status.
- `POST /api/wms/intelligence/decide`:
    Run Neural Graph-RAG + Ollama Decision Maker to select active parameter nodes and create a live WMS session.
- `GET  /api/wms/intelligence/sessions/{key}` & `GET /api/wms/intelligence/shared/{share_id}`:
    Inspect session causal subgraph, Ollama reasoning, GNN attributions, and WMS URLs.
- `PUT  /api/wms/intelligence/sessions/{key}/config`:
    Update AOI geometry, target date, or individual GNN parameter weights (or re-evaluate with Ollama).
- `PUT  /api/wms/intelligence/sessions/{key}/legend`:
    Customize color ramp, title, and value stretch for the composite or per-node WMS layer.
- `GET  /api/wms/intelligence/sessions/{key}/inspect`:
    Point query returning GNN prediction and every active parameter node's physical value at `(lon, lat)`.
- `GET  /api/wms/intelligence/sessions/{key}/export.tif`:
    Download georeferenced `float32` GeoTIFF of the GNN synthesis over the session AOI.
"""

from __future__ import annotations

import datetime
import json
import math
from typing import Annotated, Any, Dict, List, Mapping, Optional
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from backend.ai.models import IntelligenceWmsSession
from backend.app.dependencies.database import get_db
from backend.intelligence.catalog_seed import PARAMETER_SPATIAL_BINDINGS
from backend.intelligence.gnn_engine import physics_parameter_gnn
from backend.intelligence.neural_rag import neural_parameter_rag
from backend.intelligence.orchestrator import (
    STANDING_GNN_LAYERS,
    default_legend_for_parameter,
    ensure_intelligence_tables,
    intelligence_orchestrator,
    serialize_session,
    session_to_plan_dict,
)
from backend.intelligence.wms_tile_fusion import (
    hybrid_wms_fusion_engine,
    normalize_wms_bbox_to_lonlat_grids,
    parse_hex_palette,
)

router = APIRouter(prefix="/api/wms/intelligence", tags=["wms-intelligence"])

HexColor = Annotated[str, Field(pattern="^#[0-9a-fA-F]{6}$")]


class IntelligenceDecideRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=2000)
    target_date: Optional[str] = None
    aoi_geometry: Optional[Dict[str, Any]] = None
    bbox: Optional[List[float]] = None
    target_parameter_id: Optional[str] = None
    ollama_model: Optional[str] = None
    use_ollama: bool = True


class IntelligenceConfigUpdate(BaseModel):
    target_date: Optional[str] = None
    geometry: Optional[Dict[str, Any]] = None
    bbox: Optional[List[float]] = None
    clip_to_aoi: Optional[bool] = None
    node_weights: Optional[Dict[str, float]] = None
    active_node_ids: Optional[List[str]] = None
    rerun_ollama: bool = False
    prompt: Optional[str] = None


class IntelligenceLegendUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    title: str = Field(..., min_length=1, max_length=90)
    low: float = Field(..., ge=-500.0, le=10000.0)
    high: float = Field(..., ge=-500.0, le=10000.0)
    colors: List[HexColor] = Field(..., min_length=2, max_length=8)

    @model_validator(mode="after")
    def validate_range(self) -> "IntelligenceLegendUpdate":
        if self.low >= self.high:
            raise ValueError("Legend minimum must be strictly less than maximum.")
        return self


def _get_session_or_404(db: Session, key: str, shared: bool = False) -> IntelligenceWmsSession:
    ensure_intelligence_tables()
    col = IntelligenceWmsSession.share_id if shared else IntelligenceWmsSession.id
    row = db.query(IntelligenceWmsSession).filter(col == key).first()
    if not row:
        raise HTTPException(status_code=404, detail=f"Intelligence WMS session '{key}' not found.")
    return row


def _ogc_service_exception(message: str, version: str = "1.3.0", code: str = "InvalidParameterValue") -> Response:
    esc = xml_escape(message)
    if version == "1.1.1":
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<ServiceExceptionReport version="1.1.1"><ServiceException code="{code}">{esc}</ServiceException></ServiceExceptionReport>'
        )
        return Response(content=xml.encode("utf-8"), media_type="application/vnd.ogc.se_xml", status_code=200)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ServiceExceptionReport version="1.3.0" xmlns="http://www.opengis.net/ogc">'
        f'<ServiceException code="{code}">{esc}</ServiceException></ServiceExceptionReport>'
    )
    return Response(content=xml.encode("utf-8"), media_type="text/xml", status_code=200)


def _build_capabilities_xml(base_service_url: str, version: str, db: Session, scoped_session_id: Optional[str] = None) -> bytes:
    ensure_intelligence_tables()
    esc_url = xml_escape(base_service_url)

    layers_meta: List[Dict[str, Any]] = []
    if not scoped_session_id:
        for lname, spec in STANDING_GNN_LAYERS.items():
            layers_meta.append(
                {
                    "name": lname,
                    "title": spec["title"],
                    "abstract": spec["abstract"],
                    "bbox": [72.0, 27.0, 90.0, 37.5],
                    "time_default": datetime.date.today().isoformat(),
                }
            )

    q = db.query(IntelligenceWmsSession)
    if scoped_session_id:
        q = q.filter(IntelligenceWmsSession.id == scoped_session_id)
    sessions = q.order_by(IntelligenceWmsSession.updated_at.desc()).limit(35).all()

    for s in sessions:
        s_bbox = list(s.bbox or [76.8, 33.75, 78.2, 34.65])
        layers_meta.append(
            {
                "name": f"gnn:{s.id}",
                "title": f"[{s.target_date}] {s.target_parameter_name} ({s.target_unit}) — {s.region_label}",
                "abstract": f"Decision Engine: {s.decision_engine} | Prompt: {s.prompt[:180]} | Reasoning: {s.reasoning[:220]}",
                "bbox": s_bbox,
                "time_default": s.target_date,
            }
        )
        for node in s.selected_nodes or []:
            pid = node["parameter_id"]
            if pid == s.target_parameter_id:
                continue
            layers_meta.append(
                {
                    "name": f"gnn:{s.id}:{pid}",
                    "title": f"[{s.target_date}] Node Effect: {node['name']} ({node['unit']})",
                    "abstract": f"Causal driver {pid} (weight={node.get('weight', 1.0)}) -> {s.target_parameter_id}: {node.get('effect_role', '')}",
                    "bbox": s_bbox,
                    "time_default": s.target_date,
                }
            )

    layer_xml_chunks: List[str] = []
    for item in layers_meta:
        w, s_lat, e, n_lat = [float(x) for x in item["bbox"]]
        nm = xml_escape(item["name"])
        tt = xml_escape(item["title"])
        ab = xml_escape(item["abstract"])
        tm = xml_escape(item["time_default"])
        if version == "1.1.1":
            layer_xml_chunks.append(
                f'<Layer queryable="1" opaque="0">'
                f"<Name>{nm}</Name><Title>{tt}</Title><Abstract>{ab}</Abstract>"
                "<SRS>EPSG:4326</SRS><SRS>EPSG:3857</SRS>"
                f'<LatLonBoundingBox minx="{w:.6f}" miny="{s_lat:.6f}" maxx="{e:.6f}" maxy="{n_lat:.6f}"/>'
                f'<BoundingBox SRS="EPSG:4326" minx="{w:.6f}" miny="{s_lat:.6f}" maxx="{e:.6f}" maxy="{n_lat:.6f}"/>'
                f'<Dimension name="time" units="ISO8601"/>'
                f'<Extent name="time" default="{tm}">1990-01-01/2035-12-31/P1D</Extent>'
                f'<Style><Name>default</Name><Title>Scientific Color Ramp</Title>'
                f'<LegendURL width="280" height="64"><Format>image/png</Format>'
                f'<OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink" xlink:type="simple" '
                f'xlink:href="{esc_url}?SERVICE=WMS&amp;REQUEST=GetLegendGraphic&amp;LAYER={nm}&amp;FORMAT=image/png"/>'
                "</LegendURL></Style></Layer>"
            )
        else:
            layer_xml_chunks.append(
                f'<Layer queryable="1" opaque="0">'
                f"<Name>{nm}</Name><Title>{tt}</Title><Abstract>{ab}</Abstract>"
                "<CRS>EPSG:4326</CRS><CRS>CRS:84</CRS><CRS>EPSG:3857</CRS>"
                "<EX_GeographicBoundingBox>"
                f"<westBoundLongitude>{w:.6f}</westBoundLongitude>"
                f"<eastBoundLongitude>{e:.6f}</eastBoundLongitude>"
                f"<southBoundLatitude>{s_lat:.6f}</southBoundLatitude>"
                f"<northBoundLatitude>{n_lat:.6f}</northBoundLatitude>"
                "</EX_GeographicBoundingBox>"
                f'<BoundingBox CRS="CRS:84" minx="{w:.6f}" miny="{s_lat:.6f}" maxx="{e:.6f}" maxy="{n_lat:.6f}"/>'
                f'<BoundingBox CRS="EPSG:4326" minx="{s_lat:.6f}" miny="{w:.6f}" maxx="{n_lat:.6f}" maxy="{e:.6f}"/>'
                f'<Dimension name="time" units="ISO8601" default="{tm}">1990-01-01/2035-12-31/P1D</Dimension>'
                f'<Style><Name>default</Name><Title>Scientific Color Ramp</Title>'
                f'<LegendURL width="280" height="64"><Format>image/png</Format>'
                f'<OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink" xlink:type="simple" '
                f'xlink:href="{esc_url}?SERVICE=WMS&amp;REQUEST=GetLegendGraphic&amp;LAYER={nm}&amp;FORMAT=image/png"/>'
                "</LegendURL></Style></Layer>"
            )

    joined_layers = "\n".join(layer_xml_chunks)
    if version == "1.1.1":
        doc = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<WMT_MS_Capabilities version="1.1.1">\n'
            "<Service><Name>OGC:WMS</Name>"
            "<Title>GeoHarvest Physics-Guided GNN &amp; Neural RAG Intelligence WMS</Title>"
            "<Abstract>Dynamic multi-parameter environmental synthesis powered by Neural Graph-RAG, Ollama Decision Maker, and PyTorch GNN.</Abstract>"
            f'<OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink" xlink:type="simple" xlink:href="{esc_url}"/>'
            "</Service>\n"
            "<Capability><Request>"
            "<GetCapabilities><Format>application/vnd.ogc.wms_xml</Format><DCPType><HTTP><Get>"
            f'<OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink" xlink:type="simple" xlink:href="{esc_url}?"/>'
            "</Get></HTTP></DCPType></GetCapabilities>"
            "<GetMap><Format>image/png</Format><Format>image/tiff</Format><DCPType><HTTP><Get>"
            f'<OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink" xlink:type="simple" xlink:href="{esc_url}?"/>'
            "</Get></HTTP></DCPType></GetMap>"
            "<GetFeatureInfo><Format>application/json</Format><Format>text/plain</Format><Format>text/html</Format><DCPType><HTTP><Get>"
            f'<OnlineResource xmlns:xlink="http://www.w3.org/1999/xlink" xlink:type="simple" xlink:href="{esc_url}?"/>'
            "</Get></HTTP></DCPType></GetFeatureInfo>"
            "</Request><Exception><Format>application/vnd.ogc.se_xml</Format></Exception>\n"
            "<Layer><Title>GeoHarvest GNN Intelligence Layers</Title><SRS>EPSG:4326</SRS><SRS>EPSG:3857</SRS>\n"
            f"{joined_layers}\n</Layer></Capability></WMT_MS_Capabilities>"
        )
    else:
        doc = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms" xmlns:xlink="http://www.w3.org/1999/xlink">\n'
            "<Service><Name>WMS</Name>"
            "<Title>GeoHarvest Physics-Guided GNN &amp; Neural RAG Intelligence WMS</Title>"
            "<Abstract>Dynamic multi-parameter environmental synthesis powered by Neural Graph-RAG, Ollama Decision Maker, and PyTorch GNN.</Abstract>"
            f'<OnlineResource xlink:type="simple" xlink:href="{esc_url}"/>'
            "</Service>\n"
            "<Capability><Request>"
            "<GetCapabilities><Format>text/xml</Format><DCPType><HTTP><Get>"
            f'<OnlineResource xlink:type="simple" xlink:href="{esc_url}?"/>'
            "</Get></HTTP></DCPType></GetCapabilities>"
            "<GetMap><Format>image/png</Format><Format>image/tiff</Format><DCPType><HTTP><Get>"
            f'<OnlineResource xlink:type="simple" xlink:href="{esc_url}?"/>'
            "</Get></HTTP></DCPType></GetMap>"
            "<GetFeatureInfo><Format>application/json</Format><Format>text/plain</Format><Format>text/html</Format><DCPType><HTTP><Get>"
            f'<OnlineResource xlink:type="simple" xlink:href="{esc_url}?"/>'
            "</Get></HTTP></DCPType></GetFeatureInfo>"
            "</Request><Exception><Format>XML</Format></Exception>\n"
            "<Layer><Title>GeoHarvest GNN Intelligence Layers</Title><CRS>EPSG:4326</CRS><CRS>CRS:84</CRS><CRS>EPSG:3857</CRS>\n"
            f"{joined_layers}\n</Layer></Capability></WMS_Capabilities>"
        )
    return doc.encode("utf-8")


async def _resolve_layer_to_plan_and_param(
    layer_token: str,
    time_param: Optional[str],
    db: Session,
    scoped_session_id: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[str], Dict[str, Any]]:
    """Resolve `LAYERS` token (`gnn:<session_id>`, `gnn:<session_id>:<param_id>`, or `gnn:snowfall_forecast`) into `(plan, requested_param_id, legend)`."""
    ensure_intelligence_tables()
    clean = (layer_token or "").strip().split(",")[0].strip()
    if not clean and scoped_session_id:
        clean = f"gnn:{scoped_session_id}"

    # Standing GNN forecast layers
    if clean in STANDING_GNN_LAYERS or clean in ("snowfall_forecast", "snowmelt_rate", "flash_flood_risk"):
        canonical = clean if clean.startswith("gnn:") else f"gnn:{clean}"
        plan = await intelligence_orchestrator.build_standing_plan(
            layer_name=canonical,
            db=db,
            target_date=(time_param[:10] if time_param else None),
        )
        t_id = plan["target_parameter_id"]
        return plan, None, plan["legends"]["default"]

    # Session layers: `gnn:<session_id>` or `gnn:<session_id>:<param_id>` or `<session_id>`
    parts = clean.split(":")
    if parts[0] == "gnn":
        parts = parts[1:]

    sess_key = parts[0] if parts else (scoped_session_id or "")
    sub_param = parts[1] if len(parts) >= 2 else None

    row = (
        db.query(IntelligenceWmsSession)
        .filter((IntelligenceWmsSession.id == sess_key) | (IntelligenceWmsSession.share_id == sess_key))
        .first()
    )
    if not row:
        raise LookupError(f"Unknown GNN WMS layer '{layer_token}'.")

    plan = session_to_plan_dict(row)
    if time_param and len(time_param) >= 10:
        try:
            plan["target_date"] = datetime.date.fromisoformat(time_param[:10]).isoformat()
        except ValueError:
            pass

    legends = plan.get("legends") or {}
    if sub_param:
        valid_ids = {n["parameter_id"] for n in plan["selected_nodes"]}
        if sub_param not in valid_ids and sub_param not in PARAMETER_SPATIAL_BINDINGS:
            raise LookupError(f"Parameter node '{sub_param}' is not active in session '{row.id}'.")
        legend = legends.get(sub_param) or default_legend_for_parameter(sub_param)
        return plan, sub_param, legend

    legend = legends.get("default") or default_legend_for_parameter(plan["target_parameter_id"])
    return plan, None, legend


async def handle_ogc_wms_query(
    query_params: Mapping[str, str],
    base_service_url: str,
    db: Session,
    scoped_session_id: Optional[str] = None,
) -> Response:
    """In-process OGC WMS 1.1.1 & 1.3.0 dispatcher (also callable directly from `/api/wms/proxy` and `/api/wms/capabilities`)."""
    ci = {k.lower().strip(): v.strip() for k, v in query_params.items()}
    req_type = (ci.get("request") or "GetCapabilities").strip()
    req_lower = req_type.lower()
    version = ci.get("version") or ("1.1.1" if "srs" in ci else "1.3.0")
    if version not in ("1.1.1", "1.3.0"):
        version = "1.3.0"

    if req_lower == "getcapabilities":
        xml_bytes = _build_capabilities_xml(base_service_url, version, db, scoped_session_id=scoped_session_id)
        return Response(content=xml_bytes, media_type="text/xml", headers={"Cache-Control": "no-cache"})

    if req_lower == "getlegendgraphic":
        layer_tok = ci.get("layer") or ci.get("layers") or "gnn:snowfall_forecast"
        try:
            _, _, legend = await _resolve_layer_to_plan_and_param(
                layer_tok, ci.get("time"), db, scoped_session_id=scoped_session_id
            )
        except LookupError as exc:
            return _ogc_service_exception(str(exc), version=version, code="LayerNotDefined")
        png = hybrid_wms_fusion_engine.render_legend_png(legend)
        return Response(content=png, media_type="image/png")

    if req_lower in ("getmap", "getfeatureinfo"):
        layer_tok = ci.get("layers") or ci.get("query_layers") or ci.get("layer") or ""
        if not layer_tok and not scoped_session_id:
            return _ogc_service_exception("Missing LAYERS parameter.", version=version, code="MissingParameterValue")

        raw_bbox = ci.get("bbox") or ""
        try:
            bbox_parts = [float(x) for x in raw_bbox.split(",") if x.strip()]
            if len(bbox_parts) != 4 or not all(map(math.isfinite, bbox_parts)):
                raise ValueError("BBOX must have 4 finite numbers.")
            if bbox_parts[0] >= bbox_parts[2] or bbox_parts[1] >= bbox_parts[3]:
                raise ValueError("BBOX min coordinates must be less than max coordinates.")
        except ValueError as exc:
            return _ogc_service_exception(f"Invalid BBOX: {exc}", version=version, code="InvalidBBox")

        crs = ci.get("crs") or ci.get("srs") or "EPSG:4326"
        if crs.upper() not in ("EPSG:4326", "CRS:84", "EPSG:3857", "EPSG:900913"):
            return _ogc_service_exception(f"Unsupported CRS '{crs}'.", version=version, code="InvalidCRS")

        try:
            width = max(16, min(int(float(ci.get("width") or 256)), 2048))
            height = max(16, min(int(float(ci.get("height") or 256)), 2048))
        except ValueError:
            width, height = 256, 256

        try:
            plan, sub_param, legend = await _resolve_layer_to_plan_and_param(
                layer_tok, ci.get("time"), db, scoped_session_id=scoped_session_id
            )
        except LookupError as exc:
            return _ogc_service_exception(str(exc), version=version, code="LayerNotDefined")

        # Optional runtime legend overrides via query parameters (`COLOR_RAMP`, `LOW`, `HIGH`)
        eff_legend = dict(legend)
        if ci.get("color_ramp"):
            tokens = [
                ("#" + c.strip().lstrip("#"))
                for c in ci["color_ramp"].split(",")
                if len(c.strip().lstrip("#")) in (3, 6)
            ]
            if len(tokens) >= 2:
                eff_legend["colors"] = tokens[:8]
        if ci.get("low") is not None:
            try:
                eff_legend["low"] = float(ci["low"])
            except ValueError:
                pass
        if ci.get("high") is not None:
            try:
                eff_legend["high"] = float(ci["high"])
            except ValueError:
                pass

        if req_lower == "getfeatureinfo":
            raw_x = ci.get("i") if "i" in ci else ci.get("x", str(width // 2))
            raw_y = ci.get("j") if "j" in ci else ci.get("y", str(height // 2))
            try:
                px = max(0, min(int(float(raw_x)), width - 1))
                py = max(0, min(int(float(raw_y)), height - 1))
            except ValueError:
                px, py = width // 2, height // 2

            _, lon_2d, lat_2d, _ = normalize_wms_bbox_to_lonlat_grids(bbox_parts, crs, version, width, height)
            pt_lon, pt_lat = float(lon_2d[py, px]), float(lat_2d[py, px])
            info = await intelligence_orchestrator.inspect_point(plan, pt_lon, pt_lat)
            info_fmt = (ci.get("info_format") or "application/json").lower()

            if "html" in info_fmt:
                rows_html = "".join(
                    f"<tr><td>{xml_escape(p['name'])} ({xml_escape(p['parameter_id'])})</td>"
                    f"<td><b>{p['value']} {xml_escape(p['unit'])}</b></td>"
                    f"<td>{p['attribution_pct']}%</td></tr>"
                    for p in info["parameters"]
                )
                html = (
                    f"<div><h3>{xml_escape(info['target_parameter_name'])}: {info['predicted_value']} {xml_escape(info['target_unit'])}</h3>"
                    f"<p>Date: {xml_escape(info['target_date'])} · ({info['lat']}, {info['lon']}) · Engine: {xml_escape(info['gnn_engine'])}</p>"
                    f"<table border='1' cellpadding='4'><tr><th>Parameter Node</th><th>Value</th><th>GNN Effect</th></tr>{rows_html}</table></div>"
                )
                return HTMLResponse(content=html)
            if "plain" in info_fmt:
                lines = [
                    f"{info['target_parameter_name']} ({info['target_date']} @ {info['lat']}, {info['lon']}): {info['predicted_value']} {info['target_unit']}"
                ]
                for p in info["parameters"]:
                    lines.append(f"  - {p['name']} [{p['parameter_id']}]: {p['value']} {p['unit']} (GNN attribution {p['attribution_pct']}%)")
                return PlainTextResponse(content="\n".join(lines))
            return JSONResponse(content=info)

        # REQUEST=GetMap
        eval_res = await hybrid_wms_fusion_engine.evaluate_wms_request(
            plan=plan,
            bbox_parts=bbox_parts,
            crs=crs,
            version=version,
            width=width,
            height=height,
            requested_param_id=sub_param,
        )

        img_format = (ci.get("format") or "image/png").lower()
        transparent = (ci.get("transparent") or "true").lower() in ("true", "1", "yes")
        active_node_csv = ",".join(n["parameter_id"] for n in plan["selected_nodes"])
        headers = {
            "Cache-Control": "no-cache",
            "X-GeoHarvest-WMS-Source": "upstream",
            "X-GeoHarvest-GNN-Engine": eval_res["gnn_engine"],
            "X-GeoHarvest-Climate-Source": eval_res["climate_source"],
            "X-GeoHarvest-GNN-Nodes": active_node_csv[:512],
        }

        if img_format in ("image/tiff", "image/geotiff"):
            disp_id = eval_res["display_param_id"]
            node_obj = next((n for n in plan["selected_nodes"] if n["parameter_id"] == disp_id), None)
            b_name = node_obj["name"] if node_obj else plan["target_parameter_name"]
            b_unit = node_obj["unit"] if node_obj else plan["target_unit"]
            tif_bytes = hybrid_wms_fusion_engine.render_geotiff(
                field_2d=eval_res["field_2d"],
                wgs84_bbox=eval_res["wgs84_bbox"],
                band_name=b_name,
                unit=b_unit,
                aoi_geometry=plan.get("geometry"),
                clip_to_aoi=bool(plan.get("clip_to_aoi")),
            )
            return Response(content=tif_bytes, media_type="image/tiff", headers=headers)

        soft_zero = sub_param is None and plan["target_parameter_id"] in ("P_SNOWFALL", "P_SNOWMELT", "P_FLASHFLOOD")
        png_bytes = hybrid_wms_fusion_engine.render_rgba_png(
            field_2d=eval_res["field_2d"],
            native_bounds=eval_res["native_bounds"],
            out_crs=crs,
            legend=eff_legend,
            aoi_geometry=plan.get("geometry"),
            clip_to_aoi=bool(plan.get("clip_to_aoi")),
            transparent=transparent,
            soft_zero_alpha=soft_zero,
        )
        return Response(content=png_bytes, media_type="image/png", headers=headers)

    return _ogc_service_exception(f"Unsupported WMS REQUEST '{req_type}'.", version=version, code="OperationNotSupported")


@router.get("/ows")
@router.get("")
async def ogc_wms_root(request: Request, db: Session = Depends(get_db)):
    base_url = str(request.base_url).rstrip("/") + "/api/wms/intelligence/ows"
    return await handle_ogc_wms_query(request.query_params, base_url, db)


@router.get("/sessions/{key}/wms")
async def ogc_wms_for_session(key: str, request: Request, db: Session = Depends(get_db)):
    row = _get_session_or_404(db, key)
    base_url = str(request.base_url).rstrip("/") + f"/api/wms/intelligence/sessions/{row.id}/wms"
    return await handle_ogc_wms_query(request.query_params, base_url, db, scoped_session_id=row.id)


@router.get("/graph")
def get_neural_rag_causal_graph(db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Return the full Neural RAG causal parameter graph, spatial WMS bindings, and PyTorch GNN status."""
    graph = neural_parameter_rag.ensure_index(db)
    node_ids, edge_pairs = graph.to_adjacency_index()
    nodes = []
    for pid in node_ids:
        meta = graph.parameters[pid]
        binding = PARAMETER_SPATIAL_BINDINGS.get(pid) or {}
        wms_cfg = binding.get("wms")
        nodes.append(
            {
                **meta,
                "has_wms_source": wms_cfg is not None,
                "wms_layer": wms_cfg.get("layer") if wms_cfg else None,
                "wms_url": wms_cfg.get("url") if wms_cfg else None,
                "climate_variable": binding.get("climate_var"),
                "is_target": bool(binding.get("is_target")),
            }
        )
    return {
        "gnn_engine": physics_parameter_gnn.backend_name,
        "node_count": len(nodes),
        "edge_count": len(graph.edges),
        "equation_count": len(graph.equations),
        "standing_wms_layers": list(STANDING_GNN_LAYERS.keys()),
        "wms_service_url": "/api/wms/intelligence/ows",
        "nodes": nodes,
        "edges": [
            {
                "dependency_id": e.dependency_id,
                "source_param_id": e.source_param_id,
                "target_param_id": e.target_param_id,
                "interaction_type": e.interaction_type,
                "physical_mechanism": e.physical_mechanism,
                "equation_id": e.equation_id,
                "hazard_scope": list(e.hazard_scope),
            }
            for e in graph.edges
        ],
        "gnn_edge_index": edge_pairs,
    }


@router.post("/decide")
async def decide_and_create_wms_session(req: IntelligenceDecideRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    try:
        row = await intelligence_orchestrator.create_session_from_prompt(
            prompt=req.prompt,
            db=db,
            target_date=req.target_date,
            aoi_geometry=req.aoi_geometry,
            bbox=req.bbox,
            target_parameter_id=req.target_parameter_id,
            ollama_model=req.ollama_model,
            use_ollama=req.use_ollama,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return serialize_session(row)


@router.get("/sessions/{key}")
def get_intelligence_session(key: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return serialize_session(_get_session_or_404(db, key, shared=False))


@router.get("/shared/{share_id}")
def get_shared_intelligence_session(share_id: str, db: Session = Depends(get_db)) -> Dict[str, Any]:
    return serialize_session(_get_session_or_404(db, share_id, shared=True))


@router.put("/sessions/{key}/config")
async def update_intelligence_session_config(
    key: str,
    req: IntelligenceConfigUpdate,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    row = _get_session_or_404(db, key, shared=False)
    try:
        updated = await intelligence_orchestrator.update_session_config(
            row=row,
            db=db,
            target_date=req.target_date,
            geometry=req.geometry,
            bbox=req.bbox,
            clip_to_aoi=req.clip_to_aoi,
            node_weights=req.node_weights,
            active_node_ids=req.active_node_ids,
            rerun_ollama=req.rerun_ollama,
            prompt_override=req.prompt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return serialize_session(updated)


@router.put("/sessions/{key}/legend")
def update_intelligence_session_legend(
    key: str,
    legend: IntelligenceLegendUpdate,
    scope: str = Query(default="default", description="'default' or a parameter_id such as 'P_LST'"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    row = _get_session_or_404(db, key, shared=False)
    legends = dict(row.legends or {})
    legends[scope] = legend.model_dump(mode="json")
    row.legends = legends
    row.updated_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    db.commit()
    db.refresh(row)
    return serialize_session(row)


@router.get("/sessions/{key}/inspect")
async def inspect_session_coordinate(
    key: str,
    lon: Annotated[float, Query(ge=-180.0, le=180.0)],
    lat: Annotated[float, Query(ge=-90.0, le=90.0)],
    shared: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    row = _get_session_or_404(db, key, shared=shared)
    plan = session_to_plan_dict(row)
    return await intelligence_orchestrator.inspect_point(plan, lon=lon, lat=lat)


@router.get("/sessions/{key}/export.tif")
async def export_session_geotiff(
    key: str,
    param_id: Optional[str] = Query(default=None),
    width: Annotated[int, Query(ge=64, le=1024)] = 384,
    height: Annotated[int, Query(ge=64, le=1024)] = 384,
    shared: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    row = _get_session_or_404(db, key, shared=shared)
    plan = session_to_plan_dict(row)
    eval_res = await hybrid_wms_fusion_engine.evaluate_wms_request(
        plan=plan,
        bbox_parts=plan["bbox"],
        crs="CRS:84",
        version="1.3.0",
        width=width,
        height=height,
        requested_param_id=param_id,
    )
    disp_id = eval_res["display_param_id"]
    node_obj = next((n for n in plan["selected_nodes"] if n["parameter_id"] == disp_id), None)
    b_name = node_obj["name"] if node_obj else plan["target_parameter_name"]
    b_unit = node_obj["unit"] if node_obj else plan["target_unit"]
    tif_bytes = hybrid_wms_fusion_engine.render_geotiff(
        field_2d=eval_res["field_2d"],
        wgs84_bbox=eval_res["wgs84_bbox"],
        band_name=b_name,
        unit=b_unit,
        aoi_geometry=plan.get("geometry"),
        clip_to_aoi=bool(plan.get("clip_to_aoi")),
    )
    fname = f"gnn_{disp_id.lower()}_{row.target_date}.tif"
    return Response(
        content=tif_bytes,
        media_type="image/tiff",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )

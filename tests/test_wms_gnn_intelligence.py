"""Unit & Integration Tests for the Physics-Guided GNN + Neural RAG + Ollama WMS Intelligence Layer."""

from __future__ import annotations

import io
import json
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image
import pytest
import rasterio
from rasterio.io import MemoryFile

from backend.ai.services.map_intent import requests_intelligence_wms, requests_ndsi
from backend.intelligence.decision_maker import (
    ollama_decision_maker,
    parse_target_date_from_prompt,
)
from backend.intelligence.gnn_engine import PhysicsGuidedParameterGNN, physics_parameter_gnn
from backend.intelligence.neural_rag import (
    compute_semantic_projection_embedding,
    neural_parameter_rag,
)
from backend.intelligence.wms_tile_fusion import hybrid_wms_fusion_engine


def test_intent_routing_separates_ndsi_from_gnn_intelligence():
    # Classic NDSI thematic map prompts stay on NDSI route
    assert requests_ndsi("create ndsi")
    assert not requests_intelligence_wms("create ndsi")
    assert not requests_intelligence_wms("what is snowfall?")
    assert not requests_intelligence_wms("write python code to predict snowfall")

    # Multi-parameter forecasting / GNN / WMS prompts trigger intelligence layer
    assert requests_intelligence_wms("how much snowfall will happen on 2026-12-15 in Ladakh?")
    assert requests_intelligence_wms("calculate snow fall on 2026-12-20 using humidity, temperature, lst and airflow as wms")
    assert requests_intelligence_wms("predict flash flood runoff in Kargil on 2026-07-18")
    assert requests_intelligence_wms("generate snowmelt map for Zanskar tomorrow")


def test_neural_rag_embeddings_and_causal_subgraph_retrieval(db_session):
    v_snow1 = np.asarray(compute_semantic_projection_embedding("snowfall accumulation humidity airflow lst"))
    v_snow2 = np.asarray(compute_semantic_projection_embedding("how much snow fall from moisture wind and land surface temperature"))
    v_unrel = np.asarray(compute_semantic_projection_embedding("database table migration index"))
    assert float(v_snow1 @ v_snow2) > float(v_snow1 @ v_unrel) + 0.15

    bundle = neural_parameter_rag.retrieve_subgraph(
        prompt="How much snowfall will happen on 2026-12-15 with humidity, temperature, lst, and airflow?",
        db=db_session,
    )
    assert bundle["target_parameter_id"] == "P_SNOWFALL"
    node_ids = {n["parameter_id"] for n in bundle["candidate_nodes"]}
    for expected in ("P_SNOWFALL", "P_TEMP2M", "P_RH2M", "P_LST", "P_WIND10M", "P_DEM", "P_PRESS", "P_PRECIP", "P_WETBULB", "P_MFLUX"):
        assert expected in node_ids
    assert len(bundle["candidate_edges"]) >= 8
    assert len(bundle["governing_equations"]) >= 3


@pytest.mark.asyncio
async def test_ollama_decision_maker_structured_json_and_closure(db_session, monkeypatch):
    assert parse_target_date_from_prompt("snowfall on 2026-12-24 in Leh") == "2026-12-24"
    assert parse_target_date_from_prompt("snowfall on 18 Dec 2026") == "2026-12-18"

    bundle = neural_parameter_rag.retrieve_subgraph(
        prompt="How much snowfall will happen on 2026-12-15 in Leh?",
        db=db_session,
    )

    async def fake_ollama_json(*args, **kwargs):
        return (
            {
                "target_parameter_id": "P_SNOWFALL",
                "selected_node_ids": ["P_SNOWFALL", "P_TEMP2M", "P_RH2M", "P_LST", "P_WIND10M", "P_MFLUX"],
                "node_weights": {"P_RH2M": 1.65, "P_LST": 1.4, "P_WIND10M": 1.3},
                "node_roles": {"P_LST": "MODIS thermal LST controls ground snow retention"},
                "reasoning": "Ollama selected humidity, air temperature, MODIS LST, and orographic airflow for Leh snowfall.",
            },
            "qwen2.5-coder:3b",
        )

    monkeypatch.setattr(ollama_decision_maker, "_query_ollama_json", fake_ollama_json)
    decision = await ollama_decision_maker.decide(
        prompt="How much snowfall will happen on 2026-12-15 in Leh?",
        rag_bundle=bundle,
        use_ollama=True,
    )

    assert decision["ollama_used"] is True
    assert decision["decision_engine"] == "ollama:qwen2.5-coder:3b"
    assert decision["target_date"] == "2026-12-15"
    assert "Leh" in decision["region_label"]
    # Topological closure automatically includes P_DEM and P_PRESS needed by P_MFLUX / P_WETBULB
    chosen_ids = {n["parameter_id"] for n in decision["selected_nodes"]}
    assert {"P_TEMP2M", "P_RH2M", "P_LST", "P_WIND10M", "P_DEM", "P_PRESS", "P_MFLUX"}.issubset(chosen_ids)
    assert decision["node_weights"]["P_RH2M"] == pytest.approx(1.65)


def test_pytorch_physics_guided_gnn_monotonicity_and_numpy_fallback(db_session):
    assert physics_parameter_gnn.backend_name == "pytorch"

    bundle = neural_parameter_rag.retrieve_subgraph("snowfall forecast", db=db_session)
    nodes = [{**n, "weight": 1.0} for n in bundle["candidate_nodes"]]
    edges = bundle["candidate_edges"]

    h, w = 16, 16
    cold_grids = {
        "P_TEMP2M": np.full((h, w), -6.5, dtype=np.float32),
        "P_RH2M": np.full((h, w), 86.0, dtype=np.float32),
        "P_LST": np.full((h, w), -5.0, dtype=np.float32),
        "P_WIND10M": np.full((h, w), 9.0, dtype=np.float32),
        "P_PRESS": np.full((h, w), 580.0, dtype=np.float32),
        "P_DEM": np.full((h, w), 4300.0, dtype=np.float32),
        "P_PRECIP": np.full((h, w), 14.0, dtype=np.float32),
        "P_CLOUD": np.full((h, w), 88.0, dtype=np.float32),
        "P_SWDOWN": np.full((h, w), 110.0, dtype=np.float32),
        "P_SNOWCOV": np.full((h, w), 70.0, dtype=np.float32),
        "P_WETBULB": np.full((h, w), -7.4, dtype=np.float32),
        "P_MFLUX": np.full((h, w), 0.65, dtype=np.float32),
    }
    aux = {
        "wind_direction_deg": np.full((h, w), 225.0, dtype=np.float32),
        "slope_deg": np.full((h, w), 22.0, dtype=np.float32),
        "aspect_deg": np.full((h, w), 225.0, dtype=np.float32),
    }
    wms_sig = {
        "P_LST": np.full((h, w), 0.25, dtype=np.float32),
        "P_DEM": np.full((h, w), 0.75, dtype=np.float32),
    }

    res_cold = physics_parameter_gnn.evaluate_tile("P_SNOWFALL", nodes, edges, cold_grids, wms_sig, aux)
    assert res_cold["gnn_engine"] == "pytorch"
    assert float(np.mean(res_cold["prediction"])) > 8.0
    assert sum(res_cold["attributions"].values()) == pytest.approx(100.0, abs=0.5)

    # Warm air (+14 C) & warm ground LST (+18 C) must suppress snowfall to ~0
    warm_grids = {
        **cold_grids,
        "P_TEMP2M": np.full((h, w), 14.0, dtype=np.float32),
        "P_LST": np.full((h, w), 18.0, dtype=np.float32),
        "P_WETBULB": np.full((h, w), 11.5, dtype=np.float32),
    }
    res_warm = physics_parameter_gnn.evaluate_tile("P_SNOWFALL", nodes, edges, warm_grids, wms_sig, aux)
    assert float(np.mean(res_warm["prediction"])) < 0.05

    # Boosted precipitation & orographic flux weight increases predicted snowfall
    boosted_nodes = [
        {**n, "weight": 1.8 if n["parameter_id"] in ("P_PRECIP", "P_MFLUX") else 1.0}
        for n in nodes
    ]
    res_boosted = physics_parameter_gnn.evaluate_tile("P_SNOWFALL", boosted_nodes, edges, cold_grids, wms_sig, aux)
    assert float(np.mean(res_boosted["prediction"])) > float(np.mean(res_cold["prediction"]))

    # Verify NumPy fallback path works identically when _torch_model is disabled
    fallback_gnn = PhysicsGuidedParameterGNN()
    fallback_gnn._torch_model = None
    res_np = fallback_gnn.evaluate_tile("P_SNOWFALL", nodes, edges, cold_grids, wms_sig, aux)
    assert res_np["gnn_engine"] == "numpy_fallback"
    assert float(np.mean(res_np["prediction"])) > 8.0


def test_ogc_wms_endpoints_and_chat_stream_integration(client, monkeypatch):
    # Keep unit/integration tests deterministic & offline-safe without hitting external internet
    monkeypatch.setattr(hybrid_wms_fusion_engine, "allow_network_climate", False)
    monkeypatch.setattr(hybrid_wms_fusion_engine, "allow_network_wms", False)

    # 1. Chat SSE stream creates an Intelligence WMS session and returns intel_session_id
    chat_resp = client.post(
        "/api/ai/chat/stream",
        json={
            "prompt": "How much snowfall will happen on 2026-12-15 in Ladakh?",
            "provider": "ollama",
        },
    )
    assert chat_resp.status_code == 200
    done_payload = None
    for block in chat_resp.text.split("\n\n"):
        if "event: done" in block:
            for line in block.splitlines():
                if line.startswith("data:"):
                    done_payload = json.loads(line[5:].strip())
    assert done_payload is not None
    session_id = done_payload.get("intel_session_id")
    assert session_id
    assert "OGC WMS" in done_payload["text"]

    # Conversation detail preserves intel_session_id on assistant turn
    conv_res = client.get(f"/api/ai/conversations/{done_payload['conversation_id']}")
    assert conv_res.status_code == 200
    assert any(m.get("intel_session_id") == session_id for m in conv_res.json()["messages"])

    # 2. Fetch session metadata & causal subgraph
    sess_res = client.get(f"/api/wms/intelligence/sessions/{session_id}")
    assert sess_res.status_code == 200
    sess = sess_res.json()
    assert sess["target_parameter_id"] == "P_SNOWFALL"
    assert sess["target_date"] == "2026-12-15"
    assert sess["gnn_engine"] == "pytorch"
    assert any(n["parameter_id"] == "P_LST" for n in sess["selected_nodes"])
    assert any(n["parameter_id"] == "P_RH2M" for n in sess["selected_nodes"])
    assert any(n["parameter_id"] == "P_WIND10M" for n in sess["selected_nodes"])

    # 3. OGC WMS 1.3.0 GetCapabilities advertises standing & session GNN layers
    cap_res = client.get("/api/wms/intelligence/ows?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetCapabilities")
    assert cap_res.status_code == 200
    root = ET.fromstring(cap_res.content)
    xml_text = cap_res.text
    assert "gnn:snowfall_forecast" in xml_text
    assert f"gnn:{session_id}" in xml_text
    assert f"gnn:{session_id}:P_LST" in xml_text
    assert root.tag.endswith("WMS_Capabilities")

    # 4. OGC WMS GetMap (PNG in EPSG:3857 + per-node LST effect layer + GeoTIFF in EPSG:4326)
    png_res = client.get(
        "/api/wms/intelligence/ows",
        params={
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetMap",
            "LAYERS": f"gnn:{session_id}",
            "SRS": "EPSG:3857",
            "BBOX": "8550000,4000000,8700000,4150000",
            "WIDTH": "128",
            "HEIGHT": "128",
            "FORMAT": "image/png",
            "TIME": "2026-12-15",
        },
    )
    assert png_res.status_code == 200
    assert png_res.headers["content-type"].startswith("image/png")
    assert png_res.headers["x-geoharvest-gnn-engine"] == "pytorch"
    assert "P_LST" in png_res.headers["x-geoharvest-gnn-nodes"]
    img = Image.open(io.BytesIO(png_res.content))
    assert img.size == (128, 128)
    assert img.mode == "RGBA"

    # Per-node WMS sub-layer (P_LST) renders distinct spatial pixels
    lst_res = client.get(
        "/api/wms/intelligence/ows",
        params={
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetMap",
            "LAYERS": f"gnn:{session_id}:P_LST",
            "SRS": "EPSG:4326",
            "BBOX": "77.0,33.8,78.0,34.6",
            "WIDTH": "64",
            "HEIGHT": "64",
            "FORMAT": "image/png",
        },
    )
    assert lst_res.status_code == 200
    assert Image.open(io.BytesIO(lst_res.content)).size == (64, 64)

    # GeoTIFF numerical GetMap output
    tif_res = client.get(
        "/api/wms/intelligence/ows",
        params={
            "SERVICE": "WMS",
            "VERSION": "1.3.0",
            "REQUEST": "GetMap",
            "LAYERS": f"gnn:{session_id}",
            "CRS": "EPSG:4326",
            "BBOX": "33.8,77.0,34.6,78.0",
            "WIDTH": "64",
            "HEIGHT": "64",
            "FORMAT": "image/tiff",
        },
    )
    assert tif_res.status_code == 200
    with MemoryFile(tif_res.content) as mem, mem.open() as ds:
        assert ds.crs.to_string() == "EPSG:4326"
        assert (ds.width, ds.height, ds.count) == (64, 64, 1)
        arr = ds.read(1)
        assert np.isfinite(arr).any()

    # 5. OGC WMS GetFeatureInfo & GetLegendGraphic
    fi_res = client.get(
        "/api/wms/intelligence/ows",
        params={
            "SERVICE": "WMS",
            "VERSION": "1.3.0",
            "REQUEST": "GetFeatureInfo",
            "LAYERS": f"gnn:{session_id}",
            "QUERY_LAYERS": f"gnn:{session_id}",
            "CRS": "EPSG:4326",
            "BBOX": "33.8,77.0,34.6,78.0",
            "WIDTH": "128",
            "HEIGHT": "128",
            "I": "64",
            "J": "64",
            "INFO_FORMAT": "application/json",
        },
    )
    assert fi_res.status_code == 200
    fi_json = fi_res.json()
    assert fi_json["target_parameter_id"] == "P_SNOWFALL"
    assert isinstance(fi_json["predicted_value"], float)
    assert len(fi_json["parameters"]) >= 6

    leg_res = client.get(f"/api/wms/intelligence/ows?SERVICE=WMS&REQUEST=GetLegendGraphic&LAYER=gnn:{session_id}")
    assert leg_res.status_code == 200
    assert Image.open(io.BytesIO(leg_res.content)).size == (280, 64)

    # 6. Existing /api/wms/proxy, /api/wms/capabilities, and /api/wms/presets work seamlessly with GNN WMS
    presets_res = client.get("/api/wms/presets")
    assert presets_res.status_code == 200
    assert any(p["id"] == "geoharvest-gnn-intelligence-wms" for p in presets_res.json())

    proxy_cap = client.post(
        "/api/wms/capabilities",
        json={"url": "http://localhost:8000/api/wms/intelligence/ows", "version": "1.3.0"},
    )
    assert proxy_cap.status_code == 200
    assert any(l["name"] == f"gnn:{session_id}" for l in proxy_cap.json()["layers"])

    proxy_tile = client.get(
        "/api/wms/proxy",
        params={
            "TARGET_URL": "http://localhost:8000/api/wms/intelligence/ows",
            "LAYERS": f"gnn:{session_id}",
            "VERSION": "1.3.0",
            "CRS": "EPSG:4326",
            "BBOX": "33.8,77.0,34.6,78.0",
            "WIDTH": "128",
            "HEIGHT": "128",
            "STRICT": "true",
        },
    )
    assert proxy_tile.status_code == 200
    assert proxy_tile.headers["x-geoharvest-wms-source"] == "upstream"
    assert Image.open(io.BytesIO(proxy_tile.content)).size == (128, 128)

    # 7. Updating GNN node weights via REST updates session attributions cleanly
    upd_res = client.put(
        f"/api/wms/intelligence/sessions/{session_id}/config",
        json={"node_weights": {"P_RH2M": 1.9, "P_LST": 1.7}},
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["node_weights"]["P_RH2M"] == pytest.approx(1.9)

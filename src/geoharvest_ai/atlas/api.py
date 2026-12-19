"""Reusable FastAPI router factory & standalone app for GeoHarvest Atlas (Phase 6)."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException

import geoharvest_ai.experts  # noqa: F401
import geoharvest_ai.neurons  # noqa: F401
from geoharvest_ai.atlas.graph import AtlasOrchestrator
from geoharvest_ai.atlas.ollama_client import OllamaStructuredClient
from geoharvest_ai.atlas.rag import HybridScientificRAG
from geoharvest_ai.atlas.schemas import (
    AtlasAskRequest,
    AtlasAskResponse,
    AtlasForecastRequest,
    AtlasForecastResponse,
)
from geoharvest_ai.atlas.vram_manager import VRAMLeaseError, VRAMManager
from geoharvest_ai.contracts.schemas import NeuronInput, NeuronOutput
from geoharvest_ai.experts.registry import get_expert, list_experts
from geoharvest_ai.neurons.registry import create_neuron, get_neuron, list_neurons
from geoharvest_ai.ops.store import ObservatoryStore

OrchestratorProvider = Callable[[], AtlasOrchestrator]


def _default_orchestrator_factory(
    *,
    default_cube_path: Path | str | None = None,
    store: ObservatoryStore | None = None,
    postgres_dsn: str | None = None,
) -> OrchestratorProvider:
    cached: dict[str, AtlasOrchestrator] = {}

    def _provider() -> AtlasOrchestrator:
        if "instance" not in cached:
            ollama_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
            ollama_model = os.getenv("OLLAMA_MODEL", "qwen3:8b")
            dsn = postgres_dsn if postgres_dsn is not None else os.getenv("ATLAS_POSTGRES_DSN")
            cube = default_cube_path or os.getenv("GEOHARVEST_AI_CUBE_PATH")
            vram = VRAMManager(
                ollama_base_url=ollama_url,
                max_vram_gb=float(os.getenv("ATLAS_MAX_VRAM_GB", "8.0")),
                default_ollama_model=ollama_model,
            )
            client = OllamaStructuredClient(
                base_url=ollama_url,
                model=ollama_model,
                fallback_when_offline=True,
            )
            rag = HybridScientificRAG.from_default_corpus(
                postgres_dsn=dsn,
                ollama_base_url=ollama_url,
            )
            cached["instance"] = AtlasOrchestrator(
                vram_manager=vram,
                ollama_client=client,
                rag=rag,
                store=store,
                default_cube_path=cube,
            )
        return cached["instance"]

    return _provider


def create_atlas_router(
    *,
    prefix: str = "/v1",
    orchestrator_dependency: OrchestratorProvider | None = None,
    default_cube_path: Path | str | None = None,
    store: ObservatoryStore | None = None,
    postgres_dsn: str | None = None,
) -> APIRouter:
    """Build a mountable FastAPI router for GeoHarvest Atlas and stateless neuron execution."""
    router = APIRouter(prefix=prefix, tags=["geoharvest-atlas"])
    dep = orchestrator_dependency or _default_orchestrator_factory(
        default_cube_path=default_cube_path,
        store=store,
        postgres_dsn=postgres_dsn,
    )

    @router.get("/health")
    def atlas_health(
        orchestrator: AtlasOrchestrator = Depends(dep),  # noqa: B008
    ) -> dict[str, Any]:
        vram_state = orchestrator.vram.status()
        neurons = list_neurons()
        experts = list_experts()
        return {
            "status": "ok",
            "ollama_base_url": orchestrator.ollama.base_url,
            "ollama_model": orchestrator.ollama.model,
            "compute_device": "cuda" if vram_state.get("cuda_available") else "cpu",
            "cuda_available": bool(vram_state.get("cuda_available")),
            "vram": vram_state,
            "registered_neurons_count": len(neurons),
            "registered_neurons": neurons,
            "registered_experts_count": len(experts),
            "registered_experts": experts,
            "rag_backend": orchestrator.rag.active_backend,
            "rag_documents_count": orchestrator.rag.document_count,
            "observatory_store_attached": orchestrator.store is not None,
        }

    @router.get("/experts")
    def atlas_experts() -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for name in list_experts():
            cls = get_expert(name)
            items.append(
                {
                    "name": cls.name,
                    "pathway_type": cls.pathway_type,
                    "required_variables": list(cls.required_variables),
                }
            )
        return {"count": len(items), "experts": items}

    @router.post("/forecast", response_model=AtlasForecastResponse)
    def atlas_forecast(
        request: AtlasForecastRequest,
        orchestrator: AtlasOrchestrator = Depends(dep),  # noqa: B008
    ) -> AtlasForecastResponse:
        try:
            return orchestrator.run_headless_forecast(request)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except VRAMLeaseError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/ask", response_model=AtlasAskResponse)
    def atlas_ask(
        request: AtlasAskRequest,
        orchestrator: AtlasOrchestrator = Depends(dep),  # noqa: B008
    ) -> AtlasAskResponse:
        try:
            return orchestrator.ask(request)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except VRAMLeaseError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/neurons/{neuron_name}/run", response_model=NeuronOutput)
    def run_registered_neuron(neuron_name: str, payload: NeuronInput) -> NeuronOutput:
        try:
            get_neuron(neuron_name)
        except KeyError as exc:
            raise HTTPException(
                status_code=404,
                detail=f"Unknown neuron {neuron_name!r}; registered: {list_neurons()}",
            ) from exc
        try:
            # Instantiate fresh stateless neuron per HTTP request
            neuron = create_neuron(neuron_name)
            return neuron.run(payload)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return router


def create_atlas_app(
    *,
    orchestrator: AtlasOrchestrator | None = None,
    default_cube_path: Path | str | None = None,
    store: ObservatoryStore | None = None,
    postgres_dsn: str | None = None,
) -> FastAPI:
    """Create a standalone FastAPI application mounting GeoHarvest Atlas under ``/v1``."""
    app = FastAPI(
        title="GeoHarvest Atlas API",
        version="0.6.0",
        description="Neuro-symbolic Third Pole seasonal anomaly forecasting & Atlas orchestrator.",
    )
    dep: OrchestratorProvider | None = (lambda: orchestrator) if orchestrator is not None else None
    app.include_router(
        create_atlas_router(
            prefix="/v1",
            orchestrator_dependency=dep,
            default_cube_path=default_cube_path,
            store=store,
            postgres_dsn=postgres_dsn,
        )
    )
    return app


__all__ = ["OrchestratorProvider", "create_atlas_app", "create_atlas_router"]

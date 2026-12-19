"""GeoHarvest backend mount for the Phase 6 Atlas router (`/api/v1/atlas`)."""

from __future__ import annotations

import os
from threading import Lock

from backend.app.api.observatory import get_observatory_store, resolve_observatory_cube_path
from backend.app.dependencies.config import settings
from fastapi import Depends

from geoharvest_ai.atlas.api import create_atlas_router
from geoharvest_ai.atlas.graph import AtlasOrchestrator
from geoharvest_ai.atlas.ollama_client import OllamaStructuredClient
from geoharvest_ai.atlas.rag import HybridScientificRAG
from geoharvest_ai.atlas.vram_manager import VRAMManager
from geoharvest_ai.ops.store import ObservatoryStore

_ATLAS_LOCK = Lock()
_DEFAULT_VRAM: VRAMManager | None = None
_DEFAULT_RAG: HybridScientificRAG | None = None
_DEFAULT_OLLAMA: OllamaStructuredClient | None = None


def _get_shared_components() -> tuple[VRAMManager, OllamaStructuredClient, HybridScientificRAG]:
    global _DEFAULT_VRAM, _DEFAULT_OLLAMA, _DEFAULT_RAG
    with _ATLAS_LOCK:
        ollama_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        ollama_model = os.getenv("OLLAMA_MODEL", "qwen3:8b")
        if _DEFAULT_VRAM is None:
            _DEFAULT_VRAM = VRAMManager(
                ollama_base_url=ollama_url,
                max_vram_gb=float(os.getenv("ATLAS_MAX_VRAM_GB", "8.0")),
                default_ollama_model=ollama_model,
            )
        if _DEFAULT_OLLAMA is None:
            _DEFAULT_OLLAMA = OllamaStructuredClient(
                base_url=ollama_url,
                model=ollama_model,
                fallback_when_offline=True,
            )
        if _DEFAULT_RAG is None:
            _DEFAULT_RAG = HybridScientificRAG.from_default_corpus(
                ontology_path=settings.base_dir / "configs" / "physical_ontology.yaml",
                adr_path=settings.base_dir / "docs" / "ARCHITECTURE_DECISIONS.md",
                postgres_dsn=os.getenv("ATLAS_POSTGRES_DSN"),
                ollama_base_url=ollama_url,
            )
        return _DEFAULT_VRAM, _DEFAULT_OLLAMA, _DEFAULT_RAG


def get_atlas_orchestrator(
    store: ObservatoryStore = Depends(get_observatory_store),  # noqa: B008
) -> AtlasOrchestrator:
    """FastAPI dependency returning an ``AtlasOrchestrator`` bound to the active Observatory."""
    vram, ollama, rag = _get_shared_components()
    cube_path = resolve_observatory_cube_path()
    return AtlasOrchestrator(
        vram_manager=vram,
        ollama_client=ollama,
        rag=rag,
        store=store,
        ontology_path=settings.base_dir / "configs" / "physical_ontology.yaml",
        data_sources_path=settings.base_dir / "configs" / "data_sources.yaml",
        default_cube_path=cube_path if (cube_path and cube_path.exists()) else None,
    )


router = create_atlas_router(
    prefix="/api/v1/atlas",
    orchestrator_dependency=get_atlas_orchestrator,
)

__all__ = ["get_atlas_orchestrator", "router"]

"""GeoHarvest Atlas (Phase 6) — VRAM lifecycle, LangGraph orchestrator, RAG, and FastAPI shell."""

from geoharvest_ai.atlas.api import create_atlas_app, create_atlas_router
from geoharvest_ai.atlas.graph import AtlasGraphState, AtlasOrchestrator
from geoharvest_ai.atlas.neuron_pod import create_app_from_env, create_single_neuron_app
from geoharvest_ai.atlas.ollama_client import (
    OllamaStructuredClient,
    deterministic_parse_query,
    deterministic_synthesize_explanation,
    verify_explanation_grounding,
)
from geoharvest_ai.atlas.rag import (
    HybridScientificRAG,
    RagBackendName,
    RagDocument,
    RagHit,
    load_markdown_rag_documents,
    load_ontology_rag_documents,
)
from geoharvest_ai.atlas.schemas import (
    CANONICAL_LADAKH_SUBREGIONS,
    AtlasAskRequest,
    AtlasAskResponse,
    AtlasForecastRequest,
    AtlasForecastResponse,
    AtlasIntentType,
    LLMMode,
    ParsedAtlasQuery,
    normalize_subregions,
)
from geoharvest_ai.atlas.vram_manager import VRAMLeaseError, VRAMManager, VRAMOwner

__all__ = [
    "AtlasAskRequest",
    "AtlasAskResponse",
    "AtlasForecastRequest",
    "AtlasForecastResponse",
    "AtlasGraphState",
    "AtlasIntentType",
    "AtlasOrchestrator",
    "CANONICAL_LADAKH_SUBREGIONS",
    "HybridScientificRAG",
    "LLMMode",
    "OllamaStructuredClient",
    "ParsedAtlasQuery",
    "RagBackendName",
    "RagDocument",
    "RagHit",
    "VRAMLeaseError",
    "VRAMManager",
    "VRAMOwner",
    "create_app_from_env",
    "create_atlas_app",
    "create_atlas_router",
    "create_single_neuron_app",
    "deterministic_parse_query",
    "deterministic_synthesize_explanation",
    "load_markdown_rag_documents",
    "load_ontology_rag_documents",
    "normalize_subregions",
    "verify_explanation_grounding",
]

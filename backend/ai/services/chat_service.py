"""
GeoHarvest AI V1 Chat Service.

Coordinates the four V1 providers (Gemini, Claude, Ollama, Antigravity),
manages persisted multi-provider conversation history, performs automatic
Ollama model discovery, and streams responses cleanly over SSE.
"""

import asyncio
import datetime
import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.ai.config import DEFAULT_SYSTEM_PROMPT, PROVIDER_SPECS, V1_PROVIDER_IDS, ai_config
from backend.ai.models import (
    AIConversation,
    AIMessage,
    ChatRequest,
    ChatResponseOut,
    ConversationCreateRequest,
    ConversationDetail,
    ConversationSummary,
    ConversationUpdateRequest,
    MessageOut,
    ThematicMap,
    OllamaPullRequest,
    ProviderConfigRequest,
    ProviderTestRequest,
)
from backend.ai.providers import (
    AntigravityProvider,
    BaseAIProvider,
    ClaudeProvider,
    GeminiProvider,
    OllamaProvider,
    ProviderAuthError,
    ProviderRequestError,
    ProviderUnavailableError,
    normalize_turns,
)
from backend.ai.services.map_intent import (
    catalog_reply,
    extract_prompt_date_range,
    workbench_intent, workbench_followup,
    requests_intelligence_wms,
    thematic_map_reply,
)
from backend.ai.services.project_context import build_project_context
from backend.app.dependencies.database import SessionLocal
from backend.app.dependencies.config import settings
from shapely.geometry import mapping
from backend.core.processing.workflows.publication import request_snapshot
from backend.core.processing.workflows.registry import descriptor, ELEVATION
from backend.core.processing.workflows.plan import _normalized_aoi
from backend.intelligence.orchestrator import (
    format_intelligence_chat_markdown,
    intelligence_orchestrator,
    serialize_session,
)

logger = logging.getLogger("geoharvest.ai.service")


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _iso(dt: Optional[datetime.datetime]) -> str:
    return (dt or _utcnow()).isoformat()


def _derive_title(text: str) -> str:
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return "New Conversation"
    if len(clean) <= 56:
        return clean
    return clean[:53].rstrip() + "..."


def _sse_frame(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@dataclass
class PreparedChat:
    conversation_id: Optional[str]
    conversation_title: str
    auto_created_conversation: bool
    user_message_id: Optional[int]
    provider_id: str
    model: str
    provider_config: Dict[str, Any]
    turns: List[Dict[str, str]]
    system_instruction: str
    temperature: float
    local_text: str | None = None
    map_id: str | None = None
    map_index_type: str | None = None
    map_start_date: str | None = None
    map_end_date: str | None = None
    use_intelligence_wms: bool = False
    latest_prompt: str = ""
    geometry: dict | None = None
    followup: bool = False
    expected_revision: int | None = None
    submit_workflow: bool = False
    slot_context: dict | None = None


class ChatService:
    """Orchestrates V1 providers, settings, conversation persistence, and SSE streaming."""

    def __init__(self, session_factory: Callable[[], Session] = SessionLocal) -> None:
        self._session_factory = session_factory
        self.ollama = OllamaProvider()
        self.providers: Dict[str, BaseAIProvider] = {
            "gemini": GeminiProvider(),
            "claude": ClaudeProvider(),
            "ollama": self.ollama,
            "antigravity": AntigravityProvider(),
        }

    def get_provider(self, provider_id: str) -> BaseAIProvider:
        pid = ai_config.validate_provider_id(provider_id)
        return self.providers[pid]

    # ------------------------------------------------------------------
    # Provider status, model discovery & configuration
    # ------------------------------------------------------------------

    async def refresh_ollama_models(self, timeout: float = 1.5) -> Tuple[Optional[str], List[str]]:
        cfg = ai_config.get_provider_config("ollama")
        base_url = cfg.get("base_url") or PROVIDER_SPECS["ollama"]["default_base_url"]
        endpoint, models = await self.ollama.discover_models(base_url, timeout=timeout)
        if endpoint:
            ai_config.set_discovered_ollama_models(endpoint, models)
        return endpoint, models

    async def get_status(self, refresh_ollama: bool = True) -> Dict[str, Any]:
        ollama_reachable = False
        if refresh_ollama:
            endpoint, _ = await self.refresh_ollama_models(timeout=1.2)
            ollama_reachable = endpoint is not None
        status = ai_config.get_public_status()
        status["ollama"]["reachable"] = ollama_reachable
        return status

    async def list_models(self, provider_id: Optional[str] = None) -> Dict[str, Any]:
        if provider_id:
            pid = ai_config.validate_provider_id(provider_id)
            ollama_reachable: Optional[bool] = None
            if pid == "ollama":
                endpoint, models = await self.refresh_ollama_models(timeout=2.0)
                ollama_reachable = endpoint is not None
                cfg = ai_config.get_provider_config(pid)
                if not endpoint:
                    models = list(cfg.get("available_models") or [])
            else:
                cfg = ai_config.get_provider_config(pid)
                models = await self.providers[pid].list_models(cfg)
            payload: Dict[str, Any] = {
                "provider": pid,
                "models": models,
                "default_model": cfg.get("default_model") or (models[0] if models else ""),
                "allow_manual_model": cfg.get("allow_manual_model", False),
            }
            if ollama_reachable is not None:
                payload["reachable"] = ollama_reachable
            return payload

        models_map: Dict[str, List[str]] = {}
        for pid in V1_PROVIDER_IDS:
            if pid == "ollama":
                endpoint, discovered = await self.refresh_ollama_models(timeout=1.5)
                cfg = ai_config.get_provider_config(pid)
                models_map[pid] = discovered if endpoint else list(cfg.get("available_models") or [])
            else:
                cfg = ai_config.get_provider_config(pid)
                models_map[pid] = await self.providers[pid].list_models(cfg)
        return {"models": models_map}

    async def configure_provider(self, req: ProviderConfigRequest) -> Dict[str, Any]:
        pid = ai_config.validate_provider_id(req.provider)
        ai_config.update_provider(
            provider_id=pid,
            api_key=req.api_key,
            base_url=req.base_url,
            default_model=req.default_model,
            vertex_project=req.vertex_project,
            vertex_location=req.vertex_location,
            set_active=req.set_active,
        )
        ollama_reachable = False
        if pid == "ollama":
            endpoint, _ = await self.refresh_ollama_models(timeout=2.0)
            ollama_reachable = endpoint is not None

        status = ai_config.get_public_status()
        if pid == "ollama":
            status["ollama"]["reachable"] = ollama_reachable
        return {
            **status,
            "status": "ok",
            "provider": pid,
            "config": status[pid],
        }

    async def test_provider(self, req: ProviderTestRequest) -> Dict[str, Any]:
        pid = ai_config.validate_provider_id(req.provider)
        cfg = dict(ai_config.get_provider_config(pid))
        if req.api_key is not None and req.api_key.strip():
            cfg["_api_key"] = req.api_key.strip()
        if req.base_url is not None and req.base_url.strip():
            cfg["base_url"] = req.base_url.strip()
        if req.model is not None and req.model.strip():
            cfg["default_model"] = req.model.strip()
        if req.vertex_project is not None and req.vertex_project.strip():
            cfg["vertex_project"] = req.vertex_project.strip()
        if req.vertex_location is not None and req.vertex_location.strip():
            cfg["vertex_location"] = req.vertex_location.strip()

        result = await self.providers[pid].test_connection(cfg)
        if pid == "ollama" and result.get("ok") and result.get("endpoint") and not req.base_url:
            ai_config.set_discovered_ollama_models(result["endpoint"], result.get("models") or [])
        return result

    def prepare_ollama_pull(self, req: OllamaPullRequest) -> Tuple[str, str]:
        """Validates Ollama pull parameters before opening the SSE stream."""
        model = (req.model or "").strip()
        if not model:
            raise ValueError("Model tag is required (for example `qwen2.5-coder:3b`).")
        cfg = ai_config.get_provider_config("ollama")
        base_url = (req.base_url or "").strip() or cfg.get("base_url") or PROVIDER_SPECS["ollama"]["default_base_url"]
        return model, base_url

    async def stream_ollama_pull(self, model: str, base_url: str) -> AsyncIterator[str]:
        """Streams Ollama `/api/pull` progress as SSE events and refreshes available models on finish."""
        try:
            async for chunk in self.ollama.pull_model(model=model, base_url=base_url):
                yield _sse_frame("progress", chunk)

            endpoint, discovered = await self.ollama.discover_models(base_url, timeout=3.0)
            resolved_base = endpoint or base_url
            resolved_model = model
            if model in discovered:
                resolved_model = model
            elif f"{model}:latest" in discovered:
                resolved_model = f"{model}:latest"
            elif discovered:
                resolved_model = discovered[0]

            if endpoint:
                ai_config.set_discovered_ollama_models(resolved_base, discovered)
                if resolved_model:
                    ai_config.update_provider(
                        "ollama",
                        base_url=resolved_base,
                        default_model=resolved_model,
                        set_active=False,
                    )

            status = ai_config.get_public_status()
            status["ollama"]["reachable"] = endpoint is not None
            yield _sse_frame(
                "done",
                {
                    "status": "success",
                    "model": resolved_model,
                    "models": discovered,
                    "ollama": status["ollama"],
                },
            )
        except (asyncio.CancelledError, GeneratorExit):
            raise
        except ProviderUnavailableError as exc:
            yield _sse_frame("error", {"error": str(exc), "code": "provider_unavailable"})
        except ProviderRequestError as exc:
            yield _sse_frame("error", {"error": str(exc), "code": "provider_request"})
        except Exception as exc:
            logger.exception("Unexpected Ollama pull error for model=%s", model)
            yield _sse_frame("error", {"error": str(exc), "code": "unexpected_error"})

    # ------------------------------------------------------------------
    # Conversation persistence & history CRUD
    # ------------------------------------------------------------------

    @staticmethod
    def _to_message_out(msg: AIMessage) -> MessageOut:
        return MessageOut(
            map_id=msg.thematic_map.id if msg.thematic_map else None,
            map_index_type=msg.thematic_map.index_type if msg.thematic_map else None,
            intel_session_id=msg.intelligence_session.id if msg.intelligence_session else None,
            id=msg.id,
            role=msg.role,
            content=msg.content,
            provider=msg.provider,
            model=msg.model,
            is_error=bool(msg.is_error),
            created_at=_iso(msg.created_at),
        )

    @classmethod
    def _to_conversation_detail(cls, conv: AIConversation) -> ConversationDetail:
        ordered = sorted(conv.messages, key=lambda m: m.id)
        return ConversationDetail(
            id=conv.id,
            title=conv.title,
            provider=conv.provider,
            model=conv.model,
            message_count=len(ordered),
            created_at=_iso(conv.created_at),
            updated_at=_iso(conv.updated_at),
            messages=[cls._to_message_out(m) for m in ordered],
        )

    def list_conversations(self, limit: int = 50) -> List[ConversationSummary]:
        with self._session_factory() as db:
            rows = (
                db.query(AIConversation, func.count(AIMessage.id).label("msg_count"))
                .outerjoin(AIMessage, AIConversation.id == AIMessage.conversation_id)
                .group_by(AIConversation.id)
                .order_by(AIConversation.updated_at.desc(), AIConversation.created_at.desc())
                .limit(limit)
                .all()
            )
            return [
                ConversationSummary(
                    id=conv.id,
                    title=conv.title,
                    provider=conv.provider,
                    model=conv.model,
                    message_count=int(msg_count or 0),
                    created_at=_iso(conv.created_at),
                    updated_at=_iso(conv.updated_at),
                )
                for conv, msg_count in rows
            ]

    def create_conversation(self, req: Optional[ConversationCreateRequest] = None) -> ConversationDetail:
        pid = ai_config.validate_provider_id(req.provider) if (req and req.provider) else ai_config.get_active_provider()
        cfg = ai_config.get_provider_config(pid)
        default_model = (
            (req.model.strip() if req and req.model else "")
            or cfg.get("default_model")
            or ((cfg.get("available_models") or [""])[0])
        )
        if pid == "gemini":
            default_model = GeminiProvider.resolve_model(default_model, cfg)
        title = (req.title.strip() if req and req.title else "") or "New Conversation"
        now = _utcnow()

        with self._session_factory() as db:
            conv = AIConversation(
                id=uuid.uuid4().hex[:16],
                title=title,
                provider=pid,
                model=default_model,
                created_at=now,
                updated_at=now,
            )
            db.add(conv)
            db.commit()
            db.refresh(conv)
            return self._to_conversation_detail(conv)

    def get_conversation(self, conversation_id: str) -> ConversationDetail:
        with self._session_factory() as db:
            conv = db.query(AIConversation).filter(AIConversation.id == conversation_id).first()
            if not conv:
                raise LookupError(f"Conversation '{conversation_id}' not found.")
            return self._to_conversation_detail(conv)

    def update_conversation(self, conversation_id: str, req: ConversationUpdateRequest) -> ConversationDetail:
        with self._session_factory() as db:
            conv = db.query(AIConversation).filter(AIConversation.id == conversation_id).first()
            if not conv:
                raise LookupError(f"Conversation '{conversation_id}' not found.")
            if req.title is not None and req.title.strip():
                conv.title = req.title.strip()[:120]
            if req.provider is not None:
                pid = ai_config.validate_provider_id(req.provider)
                if pid != conv.provider and req.model is None:
                    cfg = ai_config.get_provider_config(pid)
                    conv.model = cfg.get("default_model") or ((cfg.get("available_models") or [""])[0])
                conv.provider = pid
            if req.model is not None and req.model.strip():
                conv.model = req.model.strip()
            if conv.provider == "gemini":
                conv.model = GeminiProvider.resolve_model(
                    conv.model,
                    ai_config.get_provider_config("gemini"),
                )
            conv.updated_at = _utcnow()
            db.commit()
            db.refresh(conv)
            return self._to_conversation_detail(conv)

    def delete_conversation(self, conversation_id: str) -> None:
        with self._session_factory() as db:
            conv = db.query(AIConversation).filter(AIConversation.id == conversation_id).first()
            if not conv:
                raise LookupError(f"Conversation '{conversation_id}' not found.")
            db.delete(conv)
            db.commit()

    # ------------------------------------------------------------------
    # Execution & SSE Streaming
    # ------------------------------------------------------------------

    def prepare_execution(self, req: ChatRequest) -> PreparedChat:
        """
        Validates provider & input, resolves target model, loads/creates persistent
        conversation, records the user turn, and returns the execution bundle.
        """
        prompt_text = (req.prompt or "").strip()
        raw_messages = [m.model_dump() for m in (req.messages or [])]
        if not prompt_text and not raw_messages:
            raise ValueError("Provide a non-empty prompt or messages list.")

        system_instruction = (req.system_instruction or "").strip() or DEFAULT_SYSTEM_PROMPT

        with self._session_factory() as db:
            project_context = build_project_context(
                db,
                settings.aois_dir,
                downloads_dir=settings.downloads_dir,
                prompt=prompt_text,
                host_home_path=settings.host_home_path,
                host_home_mount=Path("/host_home"),
            )
            system_instruction = f"{system_instruction.rstrip()}\n\n{project_context}"
            conv: Optional[AIConversation] = None
            if req.conversation_id:
                conv = db.query(AIConversation).filter(AIConversation.id == req.conversation_id).first()
                if not conv:
                    raise LookupError(f"Conversation '{req.conversation_id}' not found.")

            raw_pid = req.provider or (conv.provider if conv else None) or ai_config.get_active_provider()
            pid = ai_config.validate_provider_id(raw_pid)
            cfg = ai_config.get_provider_config(pid)

            explicit_model = (req.model or "").strip()
            same_provider_model = conv.model if (conv and conv.provider == pid and conv.model) else ""
            if pid == "gemini" and not explicit_model and same_provider_model:
                same_provider_model = GeminiProvider.resolve_model(same_provider_model, cfg)
            target_model = (
                explicit_model
                or same_provider_model
                or cfg.get("default_model")
                or ((cfg.get("available_models") or [""])[0])
            )

            latest = prompt_text or next((m["content"] for m in reversed(raw_messages) if m["role"] == "user"), "")
            intent = workbench_intent(latest)
            blocked_lst = intent == "lst_anomaly"
            map_index_type = None if blocked_lst else intent
            active = None
            if conv and (req.active_map_id or workbench_followup(latest)):
                query = db.query(ThematicMap).join(AIMessage).filter(AIMessage.conversation_id == conv.id)
                if req.active_map_id:
                    query = query.filter(ThematicMap.id == req.active_map_id)
                active = query.order_by(AIMessage.id.desc()).first()
            followup = bool(active and not intent and workbench_followup(latest))
            if followup:
                map_index_type = active.index_type
            map_id = active.id if followup else (uuid.uuid4().hex if map_index_type else None)
            geometry = None
            map_start_date, map_end_date = extract_prompt_date_range(latest) if map_index_type else (None, None)
            origins = {"dates": "explicit" if map_start_date else "missing", "geometry": "missing"}
            slot_context = {"origins": origins, "timezone": req.timezone or "UTC", "acquisition_timezone": "UTC"}
            if map_id:
                geometry = active.geometry if active else None
                if geometry:
                    origins["geometry"] = "prior_draft"
                if req.active_aoi and (not followup or geometry is None):
                    geometry = mapping(_normalized_aoi(req.active_aoi).normalize())
                    origins["geometry"] = "active_selection"
                if active and not map_start_date and map_index_type != ELEVATION:
                    map_start_date, map_end_date = active.start_date, active.end_date
                    if map_start_date:
                        origins["dates"] = "prior_draft"
                if not map_start_date and req.active_period and map_index_type != ELEVATION:
                    start, end = req.active_period
                    if start > end:
                        raise ValueError("The active search interval ends before it starts.")
                    map_start_date, map_end_date = start.isoformat(), end.isoformat()
                    origins["dates"] = "active_selection"
                if active and req.active_layer:
                    from backend.app.api.thematic_maps import layer_key, result_manifest
                    layers = result_manifest(db, active).get("outputs", [])
                    if any(o["kind"] == "raster" and layer_key(o) == req.active_layer for o in layers):
                        slot_context["selected_layer"] = req.active_layer
            use_intel = not map_id and not blocked_lst and requests_intelligence_wms(latest)
            submit_workflow = False
            if blocked_lst:
                local_text = ("Monthly LST anomalies need quality-screened Landsat 8 L2SP surface temperatures "
                              "and a qualified same-month Leh reference. No verified reference is registered. "
                              "I can summarize surface height for your basin using the Copernicus DSM.")
            elif map_id and map_index_type in ("ndsi", ELEVATION):
                code = descriptor(map_index_type)["code"]
                if not geometry:
                    local_text = f"Select or draw the basin in Atlas for the {code} analysis."
                elif map_index_type == "ndsi" and not (map_start_date and map_end_date):
                    local_text = "I have the selected basin. Which start and end dates should I use for NDSI?"
                else:
                    local_text = f"Using the selected basin for {code}. Atlas shows coverage, calculation progress and the published result."
                    submit_workflow = True
            elif map_id:
                local_text = thematic_map_reply(map_index_type, map_start_date, map_end_date)
            else:
                local_text = None if use_intel else catalog_reply(latest, project_context)
            should_persist = conv is not None or bool(prompt_text and not raw_messages)
            if not should_persist:
                turns = normalize_turns(raw_messages)
                if not turns:
                    raise ValueError("At least one non-empty user message is required.")
                return PreparedChat(
                    conversation_id=None,
                    conversation_title="Stateless Chat",
                    auto_created_conversation=False,
                    user_message_id=None,
                    provider_id=pid,
                    model=target_model,
                    provider_config=cfg,
                    turns=turns,
                    system_instruction=system_instruction,
                    temperature=req.temperature,
                    local_text=local_text,
                    map_id=map_id,
                    map_index_type=map_index_type,
                    map_start_date=map_start_date,
                    map_end_date=map_end_date,
                    use_intelligence_wms=use_intel, geometry=geometry, followup=followup,
                    expected_revision=req.expected_revision, submit_workflow=submit_workflow, slot_context=slot_context,
                    latest_prompt=latest,
                )

            now = _utcnow()
            auto_created = False
            if conv is None:
                auto_created = True
                conv = AIConversation(
                    id=uuid.uuid4().hex[:16],
                    title=_derive_title(prompt_text),
                    provider=pid,
                    model=target_model,
                    created_at=now,
                    updated_at=now,
                )
                db.add(conv)
                db.flush()
            else:
                conv.provider = pid
                if target_model:
                    conv.model = target_model
                conv.updated_at = now

            prior_turns = [
                {"role": m.role, "content": m.content}
                for m in sorted(conv.messages, key=lambda item: item.id)
                if not m.is_error
            ]

            new_user_content = prompt_text
            if not new_user_content and raw_messages:
                for item in reversed(raw_messages):
                    if item.get("role") == "user" and (item.get("content") or "").strip():
                        new_user_content = item["content"].strip()
                        break

            if not new_user_content:
                raise ValueError("Cannot send an empty user message.")

            if conv.title == "New Conversation" and not prior_turns:
                conv.title = _derive_title(new_user_content)

            user_msg = AIMessage(
                conversation_id=conv.id,
                role="user",
                content=new_user_content,
                provider=pid,
                model=target_model,
                is_error=False,
                created_at=now,
            )
            db.add(user_msg)
            db.commit()
            db.refresh(conv)
            db.refresh(user_msg)

            turns = normalize_turns(prior_turns + [{"role": "user", "content": new_user_content}])
            return PreparedChat(
                conversation_id=conv.id,
                conversation_title=conv.title,
                auto_created_conversation=auto_created,
                user_message_id=user_msg.id,
                provider_id=pid,
                model=target_model,
                provider_config=cfg,
                turns=turns,
                system_instruction=system_instruction,
                temperature=req.temperature,
                local_text=local_text,
                map_id=map_id,
                map_index_type=map_index_type,
                map_start_date=map_start_date,
                map_end_date=map_end_date,
                use_intelligence_wms=use_intel, geometry=geometry, followup=followup,
                expected_revision=req.expected_revision, submit_workflow=submit_workflow, slot_context=slot_context,
                latest_prompt=new_user_content,
            )

    def _rollback_empty_turn(self, prepared: PreparedChat) -> None:
        """Removes an unanswered user message (and empty auto-created thread) on pre-token error."""
        if prepared.user_message_id is None and not prepared.auto_created_conversation:
            return
        with self._session_factory() as db:
            if prepared.user_message_id is not None:
                msg = db.query(AIMessage).filter(AIMessage.id == prepared.user_message_id).first()
                if msg:
                    db.delete(msg)
            if prepared.auto_created_conversation and prepared.conversation_id:
                conv = db.query(AIConversation).filter(AIConversation.id == prepared.conversation_id).first()
                if conv:
                    remaining = (
                        db.query(func.count(AIMessage.id))
                        .filter(AIMessage.conversation_id == conv.id, AIMessage.id != prepared.user_message_id)
                        .scalar()
                    )
                    if not remaining:
                        db.delete(conv)
            db.commit()

    def _save_assistant_message(
        self,
        conversation_id: Optional[str],
        provider_id: str,
        model: str,
        content: str,
        is_error: bool = False,
        map_id: str | None = None,
        map_index_type: str | None = None,
        map_start_date: str | None = None,
        map_end_date: str | None = None,
        geometry: dict | None = None,
    ) -> Optional[int]:
        idx = map_index_type or "ndsi"
        default_legends = {"default": descriptor(idx)["default_legend"]} if map_id else {}
        if map_id and not conversation_id:
            with self._session_factory() as db:
                item = ThematicMap(
                    id=map_id,
                    share_id=uuid.uuid4().hex,
                    index_type=idx, geometry=geometry,
                    start_date=map_start_date,
                    end_date=map_end_date,
                    legends=default_legends,
                )
                item.selection_history = [request_snapshot(item, 1, geometry)]
                db.add(item)
                db.commit()
        if not conversation_id or not content:
            return None
        with self._session_factory() as db:
            conv = db.query(AIConversation).filter(AIConversation.id == conversation_id).first()
            if not conv:
                return None
            now = _utcnow()
            msg = AIMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=content,
                provider=provider_id,
                model=model,
                is_error=is_error,
                created_at=now,
            )
            conv.updated_at = now
            db.add(msg)
            if map_id:
                item = ThematicMap(
                    id=map_id,
                    share_id=uuid.uuid4().hex,
                    index_type=idx, geometry=geometry,
                    start_date=map_start_date,
                    end_date=map_end_date,
                    legends=default_legends,
                    message=msg,
                )
                item.selection_history = [request_snapshot(item, 1, geometry)]
                db.add(item)
            db.commit()
            db.refresh(msg)
            return msg.id

    async def _local_response(self, prepared: PreparedChat) -> ChatResponseOut:
        model = descriptor(prepared.map_index_type)["code"] if prepared.map_id else "Catalog"
        msg_id = self._save_assistant_message(
            prepared.conversation_id,
            "GeoHarvest",
            model,
            prepared.local_text,
            map_id=None if prepared.followup else prepared.map_id,
            geometry=prepared.geometry,
            map_index_type=prepared.map_index_type,
            map_start_date=prepared.map_start_date,
            map_end_date=prepared.map_end_date,
        )
        metadata: Dict[str, Any] = {"message_id": msg_id}
        if prepared.map_id:
            metadata["map_id"] = prepared.map_id
            metadata["map_index_type"] = prepared.map_index_type or "ndsi"
            from fastapi import HTTPException
            from backend.app.api import thematic_maps
            with self._session_factory() as db:
                item = db.get(ThematicMap, prepared.map_id)
                try:
                    if prepared.followup:
                        if prepared.expected_revision is not None and item.revision != prepared.expected_revision:
                            raise HTTPException(409, "The draft changed. Refresh Atlas.")
                        changed = {}
                        if not item.geometry and prepared.geometry:
                            changed["geometry"] = prepared.geometry
                        if prepared.map_start_date and (prepared.map_start_date, prepared.map_end_date) != (item.start_date, item.end_date):
                            changed.update(start_date=prepared.map_start_date, end_date=prepared.map_end_date)
                        if changed:
                            patch = thematic_maps.Selection(expected_revision=item.revision, **changed)
                            thematic_maps.set_selection(item.id, patch, db)
                    if prepared.submit_workflow:
                        await thematic_maps.run(item.id, db)
                except HTTPException as exc:
                    db.rollback()
                    prepared.local_text = f"Atlas could not start this run. {exc.detail}"
                    msg = db.get(AIMessage, msg_id) if msg_id else None
                    if msg:
                        msg.content = prepared.local_text
                        db.commit()
                missing = []
                if not item.geometry:
                    missing.append("geometry")
                if item.index_type != ELEVATION and not (item.start_date and item.end_date):
                    missing.append("dates")
                metadata["workbench"] = {**(prepared.slot_context or {}), "schema_version": 1, "intent": "analyze", "version": "1",
                                         "unresolved": missing, "request_id": item.id, "revision": item.revision,
                                         "workflow": item.index_type, "job_id": item.job_id,
                                         "share_url": f"/maps/{item.share_id}"}
        return ChatResponseOut(conversation_id=prepared.conversation_id, provider="GeoHarvest", model=model,
                               text=prepared.local_text, metadata=metadata)

    async def _intelligence_response(self, prepared: PreparedChat) -> ChatResponseOut:
        ollama_model = prepared.model if prepared.provider_id == "ollama" else None
        with self._session_factory() as db:
            row = await intelligence_orchestrator.create_session_from_prompt(
                prompt=prepared.latest_prompt,
                db=db,
                ollama_model=ollama_model,
                use_ollama=True,
            )
            payload = serialize_session(row)
            session_id = row.id
            model_label = f"GNN · {row.decision_engine}"

        reply_md = format_intelligence_chat_markdown(payload)
        msg_id = self._save_assistant_message(
            prepared.conversation_id,
            "GeoHarvest",
            model_label,
            reply_md,
        )
        if msg_id is not None:
            with self._session_factory() as db:
                from backend.ai.models import IntelligenceWmsSession

                s_row = db.get(IntelligenceWmsSession, session_id)
                if s_row:
                    s_row.message_id = msg_id
                    db.commit()

        return ChatResponseOut(
            conversation_id=prepared.conversation_id,
            provider="GeoHarvest",
            model=model_label,
            text=reply_md,
            metadata={
                "message_id": msg_id,
                "intel_session_id": session_id,
                "wms_service_url": payload["wms"]["service_url"],
                "wms_layer": payload["wms"]["primary_layer"],
            },
        )

    async def chat(self, req: ChatRequest) -> ChatResponseOut:
        prepared = self.prepare_execution(req)
        if prepared.use_intelligence_wms:
            return await self._intelligence_response(prepared)
        if prepared.local_text:
            return await self._local_response(prepared)
        provider = self.get_provider(prepared.provider_id)

        try:
            text = await provider.chat(
                messages=prepared.turns,
                model=prepared.model,
                config=prepared.provider_config,
                system_instruction=prepared.system_instruction,
                temperature=prepared.temperature,
            )
        except Exception:
            self._rollback_empty_turn(prepared)
            raise

        msg_id = self._save_assistant_message(
            conversation_id=prepared.conversation_id,
            provider_id=prepared.provider_id,
            model=prepared.model,
            content=text,
            is_error=False,
        )
        return ChatResponseOut(
            conversation_id=prepared.conversation_id,
            provider=prepared.provider_id,
            model=prepared.model,
            text=text,
            finish_reason="stop",
            metadata={"message_id": msg_id} if msg_id is not None else {},
        )

    async def stream_prepared_events(self, prepared: PreparedChat) -> AsyncIterator[str]:
        """Streams SSE frames from an already-validated `PreparedChat` execution bundle."""
        if prepared.use_intelligence_wms:
            reply = await self._intelligence_response(prepared)
            meta = {
                "conversation_id": reply.conversation_id,
                "title": prepared.conversation_title,
                "provider": reply.provider,
                "model": reply.model,
            }
            yield _sse_frame("meta", meta)
            if "workbench" in reply.metadata:
                yield _sse_frame("action", reply.metadata["workbench"])
            yield _sse_frame("done", {**meta, **reply.metadata, "text": reply.text})
            return
        if prepared.local_text:
            reply = await self._local_response(prepared)
            meta = {"conversation_id": reply.conversation_id, "title": prepared.conversation_title,
                    "provider": reply.provider, "model": reply.model}
            yield _sse_frame("meta", meta)
            yield _sse_frame("done", {**meta, **reply.metadata, "text": reply.text})
            return
        provider = self.get_provider(prepared.provider_id)
        yield _sse_frame(
            "meta",
            {
                "conversation_id": prepared.conversation_id,
                "title": prepared.conversation_title,
                "provider": prepared.provider_id,
                "model": prepared.model,
            },
        )

        accumulated: List[str] = []
        completed = False
        try:
            async for delta in provider.stream_chat(
                messages=prepared.turns,
                model=prepared.model,
                config=prepared.provider_config,
                system_instruction=prepared.system_instruction,
                temperature=prepared.temperature,
            ):
                if delta:
                    accumulated.append(delta)
                    yield _sse_frame("delta", {"delta": delta})

            completed = True
            full_text = "".join(accumulated)
            msg_id = self._save_assistant_message(
                conversation_id=prepared.conversation_id,
                provider_id=prepared.provider_id,
                model=prepared.model,
                content=full_text,
                is_error=False,
            )
            yield _sse_frame(
                "done",
                {
                    "conversation_id": prepared.conversation_id,
                    "title": prepared.conversation_title,
                    "provider": prepared.provider_id,
                    "model": prepared.model,
                    "text": full_text,
                    "message_id": msg_id,
                },
            )
        except (asyncio.CancelledError, GeneratorExit):
            if not completed:
                if accumulated:
                    partial = "".join(accumulated).rstrip() + "\n\n_[Generation stopped]_"
                    self._save_assistant_message(
                        conversation_id=prepared.conversation_id,
                        provider_id=prepared.provider_id,
                        model=prepared.model,
                        content=partial,
                        is_error=False,
                    )
                else:
                    self._rollback_empty_turn(prepared)
            raise
        except ProviderAuthError as exc:
            if not accumulated:
                self._rollback_empty_turn(prepared)
            yield _sse_frame(
                "error",
                {"error": str(exc), "code": "provider_auth", "provider": prepared.provider_id},
            )
        except ProviderUnavailableError as exc:
            if not accumulated:
                self._rollback_empty_turn(prepared)
            yield _sse_frame(
                "error",
                {"error": str(exc), "code": "provider_unavailable", "provider": prepared.provider_id},
            )
        except ProviderRequestError as exc:
            if not accumulated:
                self._rollback_empty_turn(prepared)
            yield _sse_frame(
                "error",
                {"error": str(exc), "code": "provider_request", "provider": prepared.provider_id},
            )
        except Exception as exc:
            logger.exception("Unexpected streaming failure for provider=%s", prepared.provider_id)
            if not accumulated:
                self._rollback_empty_turn(prepared)
            yield _sse_frame(
                "error",
                {"error": str(exc), "code": "unexpected_error", "provider": prepared.provider_id},
            )


chat_service = ChatService()

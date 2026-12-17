"""
SQLAlchemy ORM and Pydantic models for GeoHarvest AI V1.
Supports persisted conversations and multi-provider message history.
"""

import datetime
from typing import Any, Dict, List, Literal, Optional
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import backref, relationship
from pydantic import BaseModel, Field

from backend.ai.config import get_default_gemini_model
from backend.app.dependencies.database import Base

ProviderLiteral = Literal["gemini", "claude", "ollama", "antigravity"]
MessageRoleLiteral = Literal["user", "assistant", "system"]


class AIConversation(Base):
    """Persisted AI chat thread preserving history across provider switches."""

    __tablename__ = "ai_conversations"

    id = Column(String, primary_key=True)
    title = Column(String, nullable=False, default="New Conversation")
    provider = Column(String, nullable=False, default="gemini")
    model = Column(String, nullable=False, default=get_default_gemini_model)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    messages = relationship(
        "AIMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="AIMessage.id",
    )


class AIMessage(Base):
    """Individual turn inside a conversation, tracking which provider/model generated it."""

    __tablename__ = "ai_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False)  # "user" | "assistant"
    content = Column(Text, nullable=False, default="")
    provider = Column(String, nullable=True)
    model = Column(String, nullable=True)
    is_error = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    conversation = relationship("AIConversation", back_populates="messages")


class ThematicMap(Base):
    __tablename__ = "thematic_maps"

    id = Column(String, primary_key=True)
    share_id = Column(String, unique=True, nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}
    display = Column(JSON, nullable=True)
    assessment = Column(JSON)
    previous_job_id = Column(String)
    selection_history = Column(JSON, nullable=True)
    message_id = Column(Integer, ForeignKey("ai_messages.id", ondelete="SET NULL"), unique=True)
    index_type = Column(String, nullable=False, default="ndsi")
    geometry = Column(JSON)
    start_date = Column(String)
    end_date = Column(String)
    max_cloud_cover = Column(Float, nullable=False, default=80.0)
    composite_mode = Column(String, nullable=False, default="daily")
    legends = Column(JSON, nullable=False, default=dict)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="SET NULL"))
    message = relationship("AIMessage", backref=backref("thematic_map", uselist=False))


class ThematicPublication(Base):
    __tablename__ = "thematic_publications"

    id = Column(String, primary_key=True)
    map_id = Column(String, ForeignKey("thematic_maps.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(String, ForeignKey("jobs.id"), nullable=False)
    revision = Column(Integer, nullable=False)
    layers = Column(JSON, nullable=False)
    selection = Column(JSON, nullable=False)


class IntelligenceWmsSession(Base):
    """Persisted GNN + Neural RAG + Ollama causal parameter decision & dynamic OGC WMS session."""

    __tablename__ = "intelligence_wms_sessions"

    id = Column(String, primary_key=True)
    share_id = Column(String, unique=True, nullable=False, index=True)
    message_id = Column(Integer, ForeignKey("ai_messages.id", ondelete="SET NULL"), unique=True, nullable=True)
    prompt = Column(Text, nullable=False, default="")
    target_parameter_id = Column(String, nullable=False, default="P_SNOWFALL")
    target_parameter_name = Column(String, nullable=False, default="Snowfall Accumulation & Solid Phase Intensity")
    target_unit = Column(String, nullable=False, default="cm")
    target_date = Column(String, nullable=False)
    region_label = Column(String, nullable=False, default="Ladakh")
    bbox = Column(JSON, nullable=False)  # [min_lon, min_lat, max_lon, max_lat]
    geometry = Column(JSON, nullable=True)
    clip_to_aoi = Column(Boolean, nullable=False, default=True)
    decision_engine = Column(String, nullable=False, default="graph_rag_physics_planner")
    ollama_model = Column(String, nullable=True)
    vector_backend = Column(String, nullable=False, default="local_tensor_384d")
    reasoning = Column(Text, nullable=False, default="")
    selected_nodes = Column(JSON, nullable=False, default=list)
    causal_edges = Column(JSON, nullable=False, default=list)
    governing_equations = Column(JSON, nullable=False, default=list)
    node_weights = Column(JSON, nullable=False, default=dict)
    attributions = Column(JSON, nullable=False, default=dict)
    diagnostics = Column(JSON, nullable=False, default=dict)
    legends = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

    message = relationship("AIMessage", backref=backref("intelligence_session", uselist=False))


# =============================================================================
# Pydantic Request & Response Schemas
# =============================================================================


class ChatMessageInput(BaseModel):
    role: MessageRoleLiteral
    content: str


class ChatRequest(BaseModel):
    active_period: tuple[datetime.date, datetime.date] | None = None
    active_layer: Optional[str] = Field(None, max_length=160)
    timezone: Optional[str] = Field(None, max_length=80)
    active_aoi: Optional[dict] = None
    active_map_id: Optional[str] = None
    expected_revision: Optional[int] = None
    conversation_id: Optional[str] = None
    prompt: Optional[str] = None
    messages: Optional[List[ChatMessageInput]] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    system_instruction: Optional[str] = None


class ProviderConfigRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    default_model: Optional[str] = None
    vertex_project: Optional[str] = None
    vertex_location: Optional[str] = None
    set_active: bool = True


class ProviderTestRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    vertex_project: Optional[str] = None
    vertex_location: Optional[str] = None


class OllamaPullRequest(BaseModel):
    model: str
    base_url: Optional[str] = None


class ConversationCreateRequest(BaseModel):
    title: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None


class ConversationUpdateRequest(BaseModel):
    title: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None


class MessageOut(BaseModel):
    map_id: Optional[str] = None
    map_index_type: Optional[str] = None
    intel_session_id: Optional[str] = None
    id: int
    role: str
    content: str
    provider: Optional[str] = None
    model: Optional[str] = None
    is_error: bool = False
    created_at: str


class ConversationSummary(BaseModel):
    id: str
    title: str
    provider: str
    model: str
    message_count: int
    created_at: str
    updated_at: str


class ConversationDetail(ConversationSummary):
    messages: List[MessageOut] = Field(default_factory=list)


class ChatResponseOut(BaseModel):
    conversation_id: Optional[str] = None
    provider: str
    model: str
    text: str
    finish_reason: str = "stop"
    metadata: Dict[str, Any] = Field(default_factory=dict)

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class QualificationModel(Base):
    __tablename__ = "qualifications"
    __table_args__ = (
        Index("idx_qual_lead_status", "tenant_id", "lead_status", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    call_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("call_sessions.id", ondelete="CASCADE"), unique=True
    )
    lead_status: Mapped[str] = mapped_column(String(50))
    is_relevant: Mapped[bool] = mapped_column(Boolean)
    target_region: Mapped[str | None] = mapped_column(String(255))
    budget: Mapped[str | None] = mapped_column(String(255))
    purpose: Mapped[str | None] = mapped_column(String(50))
    property_type: Mapped[str | None] = mapped_column(String(255))
    timeline: Mapped[str | None] = mapped_column(String(255))
    # Conversation intelligence for managers and AI quality control.
    customer_mood: Mapped[str | None] = mapped_column(String(20))  # positive|neutral|negative
    objections: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    next_step: Mapped[str | None] = mapped_column(Text)
    ai_score: Mapped[int | None] = mapped_column(Integer)  # 1-10 call quality (LLM-judged)
    ai_summary: Mapped[str | None] = mapped_column(Text)
    transcript: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    raw_extraction: Mapped[dict | None] = mapped_column(JSONB)
    follow_up_needed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    follow_up_reason: Mapped[str | None] = mapped_column(Text)
    manager_handoff_needed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    manager_handoff_reason: Mapped[str | None] = mapped_column(Text)
    # Sales pipeline stage set by managers in the dashboard (CRM-lite).
    lead_stage: Mapped[str] = mapped_column(String(20), server_default="NEW")
    manager_note: Mapped[str | None] = mapped_column(Text)
    stage_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CallSessionModel(Base):
    __tablename__ = "call_sessions"
    __table_args__ = (
        Index("idx_calls_tenant", "tenant_id", text("created_at DESC")),
        Index("idx_calls_contact", "tenant_id", "contact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campaigns.id"))
    contact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contacts.id"))
    vapi_call_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    phone_number: Mapped[str] = mapped_column(String(50))
    direction: Mapped[str] = mapped_column(String(10), server_default="OUTBOUND")
    call_status: Mapped[str] = mapped_column(String(50))
    ended_reason: Mapped[str | None] = mapped_column(String(100))
    is_answered: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    duration_seconds: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    recording_url: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(10, 4))
    error_message: Mapped[str | None] = mapped_column(Text)
    # Live actions the agent took mid-call via tools (manager alert, callback request, ...).
    agent_actions: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

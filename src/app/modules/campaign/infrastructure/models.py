import uuid
from datetime import datetime, time

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CampaignModel(Base):
    __tablename__ = "campaigns"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(255))
    type: Mapped[str] = mapped_column(String(50), server_default="REACTIVATION")
    # DRAFT -> RUNNING <-> PAUSED -> COMPLETED
    status: Mapped[str] = mapped_column(String(50), server_default="DRAFT")
    timezone: Mapped[str] = mapped_column(String(64), server_default="Asia/Tashkent")
    call_window_start: Mapped[time] = mapped_column(Time, server_default=text("'10:00'"))
    call_window_end: Mapped[time] = mapped_column(Time, server_default=text("'20:00'"))
    max_attempts: Mapped[int] = mapped_column(Integer, server_default=text("2"))
    retry_delay_minutes: Mapped[int] = mapped_column(Integer, server_default=text("120"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContactModel(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("tenant_id", "phone_number", name="uq_tenant_phone"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    phone_number: Mapped[str] = mapped_column(String(50))
    first_name: Mapped[str | None] = mapped_column(String(100))
    crm_external_id: Mapped[str | None] = mapped_column(String(100))
    do_not_call: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Extra CRM columns kept as-is ("Интересовался", "Комментарий", ...); fed to the agent.
    attributes: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CampaignContactModel(Base):
    """A contact's place in a campaign's dial queue."""

    __tablename__ = "campaign_contacts"
    __table_args__ = (
        UniqueConstraint("campaign_id", "contact_id", name="uq_campaign_contact"),
        Index(
            "idx_campaign_contacts_due",
            "campaign_id",
            "next_attempt_at",
            postgresql_where=text("status = 'QUEUED'"),
        ),
        Index("idx_campaign_contacts_call", "last_call_session_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"))
    contact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"))
    # QUEUED -> IN_PROGRESS -> (QUEUED for retry) -> DONE | FAILED | SKIPPED
    status: Mapped[str] = mapped_column(String(20), server_default="QUEUED")
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_call_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    last_outcome: Mapped[str | None] = mapped_column(String(50))
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

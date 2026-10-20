"""Transactional inbox indexes. Content and provider payloads live in ClickHouse."""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import Column, DateTime, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel
from modules.templates.model import utcnow


def uid() -> str:
    return str(uuid4())


def timefield(nullable=False):
    return Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True)) if nullable else Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))


class Conversation(SQLModel, table=True):
    __tablename__ = "inbox_conversations"
    __table_args__ = (Index("ix_inbox_conversation_activity", "waba_id", "phone_number_id", "last_activity_at", "id"),)
    id: str = Field(default_factory=uid, primary_key=True)
    connection_id: int | None = None
    waba_id: str
    phone_number_id: str
    contact_id: int | None = Field(default=None, foreign_key="contacts.id", ondelete="SET NULL")
    phone: str | None = None
    profile_name: str = ""
    last_message_id: str | None = None
    last_activity_at: datetime = timefield()
    last_inbound_at: datetime | None = timefield(True)
    next_seq: int = 0
    read_seq: int = 0
    unread_count: int = 0
    revision: int = 0


class IdentityAlias(SQLModel, table=True):
    __tablename__ = "inbox_identity_aliases"
    __table_args__ = (UniqueConstraint("waba_id", "phone_number_id", "kind", "value"),)
    id: str = Field(default_factory=uid, primary_key=True)
    waba_id: str
    phone_number_id: str
    kind: str
    value: str
    conversation_id: str = Field(foreign_key="inbox_conversations.id", index=True)


class MessageKey(SQLModel, table=True):
    __tablename__ = "inbox_message_keys"
    __table_args__ = (UniqueConstraint("waba_id", "phone_number_id", "wamid"), Index("ix_inbox_thread_seq", "conversation_id", "seq"), Index("ix_inbox_message_expiry", "expired", "created_at"))
    id: str = Field(default_factory=uid, primary_key=True)
    conversation_id: str = Field(foreign_key="inbox_conversations.id")
    waba_id: str
    phone_number_id: str
    wamid: str | None = None
    direction: str
    seq: int | None = None
    projected: bool = False
    expired: bool = False
    provider_at: datetime | None = timefield(True)
    created_at: datetime = timefield()


class Change(SQLModel, table=True):
    __tablename__ = "inbox_changes"
    __table_args__ = (UniqueConstraint("conversation_id", "revision"),)
    id: str = Field(default_factory=uid, primary_key=True)
    conversation_id: str = Field(foreign_key="inbox_conversations.id", index=True)
    revision: int
    message_id: str | None = None
    kind: str
    created_at: datetime = timefield()


class Receipt(SQLModel, table=True):
    __tablename__ = "webhook_receipts"
    __table_args__ = (Index("ix_webhook_receipt_cleanup", "state", "archive_expired", "completed_at"),)
    id: str = Field(primary_key=True)
    app_ref: str
    waba_id: str = ""
    phone_number_id: str = ""
    digest: str
    received_at: datetime = timefield()
    completed_at: datetime | None = timefield(True)
    state: str = Field(default="PENDING", index=True)
    progress: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    attempts: int = 0
    replayed_by: int | None = None
    archive_expired: bool = False


class ConsentClock(SQLModel, table=True):
    __tablename__ = "inbox_consent_clocks"
    __table_args__ = (UniqueConstraint("waba_id", "phone"),)
    id: str = Field(default_factory=uid, primary_key=True)
    waba_id: str
    phone: str
    provider_at: datetime | None = timefield(True)
    suppressed: bool = True


class SendIntent(SQLModel, table=True):
    __tablename__ = "inbox_send_intents"
    __table_args__ = (UniqueConstraint("sent_by", "request_key"), Index("ix_inbox_send_due", "state", "due_at"))
    id: str = Field(default_factory=uid, primary_key=True)
    message_id: str = Field(foreign_key="inbox_message_keys.id", unique=True)
    sent_by: int = Field(foreign_key="users.id")
    request_key: str
    payload_hash: str
    state: str = "STAGING"
    attempt_id: str | None = None
    due_at: datetime = timefield()
    created_at: datetime = timefield()


class SendAttempt(SQLModel, table=True):
    __tablename__ = "inbox_send_attempts"
    id: str = Field(default_factory=uid, primary_key=True)
    intent_id: str = Field(foreign_key="inbox_send_intents.id", index=True)
    state: str = "IN_FLIGHT"
    wamid: str | None = None
    started_at: datetime = timefield()
    finished_at: datetime | None = timefield(True)


class Job(SQLModel, table=True):
    __tablename__ = "inbox_jobs"
    id: str = Field(default_factory=uid, primary_key=True)
    kind: str
    reference: str
    scope: str = ""
    state: str = Field(default="PENDING", index=True)
    attempts: int = 0
    due_at: datetime = timefield()
    error: str | None = None
    generation: int = 0
    __table_args__ = (UniqueConstraint("kind", "reference"), Index("ix_inbox_jobs_due", "state", "due_at"))


class MediaAsset(SQLModel, table=True):
    __tablename__ = "inbox_media_assets"
    __table_args__ = (Index("ix_inbox_media_cleanup", "state", "created_at"),)
    id: str = Field(default_factory=uid, primary_key=True)
    waba_id: str
    phone_number_id: str
    message_id: str | None = Field(default=None, index=True)
    provider_id: str | None = None
    object_key: str
    mime: str
    kind: str
    filename: str = "attachment"
    checksum: str | None = None
    size: int | None = None
    state: str = "PENDING"
    created_at: datetime = timefield()


class ProviderRoute(SQLModel, table=True):
    __tablename__ = "inbox_provider_routes"
    __table_args__ = (UniqueConstraint("waba_id", "phone_number_id", "wamid"),)
    id: str = Field(default_factory=uid, primary_key=True)
    waba_id: str
    phone_number_id: str
    wamid: str
    message_id: str | None = None
    attempt_id: str | None = None
    broadcast_id: int | None = None
    contact_id: int | None = None
    created_at: datetime = timefield()


class SenderBudget(SQLModel, table=True):
    __tablename__ = "inbox_sender_budgets"
    phone_number_id: str = Field(primary_key=True)
    next_at: datetime = timefield()
    blocked_until: datetime | None = timefield(True)


class PendingStatus(SQLModel, table=True):
    """A scoped route and raw reference for a callback preceding its send response."""
    __tablename__ = "inbox_pending_statuses"
    id: str = Field(primary_key=True)
    receipt_id: str = Field(foreign_key="webhook_receipts.id", index=True)
    path: str
    waba_id: str
    phone_number_id: str
    wamid: str = Field(index=True)
    resolved: bool = False


class RouteBackfill(SQLModel, table=True):
    __tablename__ = "inbox_route_backfill"
    id: int = Field(default=1, primary_key=True)
    through_broadcast: int
    broadcast_id: int = 0
    contact_id: int = 0
    wamid: str = ""
    done: bool = False

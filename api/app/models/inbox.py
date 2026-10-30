"""Transactional inbox indexes. Content and provider payloads live in ClickHouse."""
from datetime import datetime

from sqlalchemy import Column, DateTime, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.ids import UUID_TYPE, id_field, ref
from app.models.templates import utcnow


def timefield(nullable=False):
    return Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True)) if nullable else Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))


class Conversation(SQLModel, table=True):
    __tablename__ = "inbox_conversations"
    __table_args__ = (Index("ix_inbox_conversation_activity", "waba_id", "phone_number_id", "last_activity_at", "id"),)
    id: str = id_field()
    connection_id: str | None = Field(default=None, sa_type=UUID_TYPE)
    waba_id: str
    phone_number_id: str
    contact_id: str | None = ref("contacts", default=None, ondelete="SET NULL")
    phone: str | None = None
    profile_name: str = ""
    last_message_id: str | None = None
    last_activity_at: datetime = timefield()
    last_inbound_at: datetime | None = timefield(True)
    next_seq: int = 0
    read_seq: int = 0
    unread_count: int = 0
    revision: int = 0


class MessageKey(SQLModel, table=True):
    __tablename__ = "inbox_message_keys"
    __table_args__ = (UniqueConstraint("waba_id", "phone_number_id", "wamid"), Index("ix_inbox_thread_seq", "conversation_id", "seq"), Index("ix_inbox_message_expiry", "expired", "created_at"))
    id: str = id_field()
    conversation_id: str = ref("inbox_conversations")
    waba_id: str
    phone_number_id: str
    wamid: str | None = None
    direction: str
    seq: int | None = None
    projected: bool = False
    expired: bool = False
    provider_at: datetime | None = timefield(True)
    created_at: datetime = timefield()


class MediaAsset(SQLModel, table=True):
    __tablename__ = "inbox_media_assets"
    __table_args__ = (Index("ix_inbox_media_cleanup", "state", "created_at"),)
    id: str = id_field()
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
    # An incoming download's tries and when the next may start.
    attempts: int = 0
    due_at: datetime = timefield()

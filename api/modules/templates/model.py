from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Aware UTC. Every timestamp column here is TIMESTAMPTZ and would reject
    a naive value outright rather than silently truncating the offset."""
    return datetime.now(timezone.utc)


class Template(SQLModel, table=True):
    __tablename__ = "templates"

    id: Optional[int] = Field(default=None, primary_key=True)
    # Metadata only — visibility is scoped by waba_id, not by owner. NULL for
    # templates imported from Meta, which have no local creator.
    owner_id: Optional[int] = Field(
        default=None,
        foreign_key="users.id",
        description="The user who submitted this template, if it originated here.",
    )
    channel: str = Field(default="whatsapp", index=True)
    name: str = Field(index=True)
    category: str
    language: str = Field(default="en_US")
    # Holds header/body/footer/buttons as sent by TemplateCreate — same
    # denormalized-JSON approach as Contact.phone, since components are
    # only ever read/written as a whole, never queried by sub-field.
    components: dict = Field(sa_column=Column(JSONB, nullable=False))

    # Meta review state. Every submitted template lands as PENDING and is
    # moved on by the message_template_status_update webhook, or by the
    # /templates/sync poll when webhooks are unavailable.
    status: str = Field(default="PENDING", index=True)
    # Meta's own template id — the join key for webhook events.
    meta_template_id: Optional[str] = Field(default=None, index=True)
    waba_id: Optional[str] = Field(default=None, index=True)
    # Populated on REJECTED; Meta returns a coarse enum, not free text.
    rejected_reason: Optional[str] = None
    # GREEN / YELLOW / RED once the template has sent enough messages.
    quality_score: Optional[str] = None
    # timezone=True throughout: we always write aware UTC, and a naive column
    # would reject it outright rather than silently truncating the offset.
    status_updated_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

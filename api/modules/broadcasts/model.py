from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from modules.contacts.model import OptOut
from modules.templates.model import utcnow


class Broadcast(SQLModel, table=True):
    """A local broadcast sends one approved template to an upload; progress lives here and
    outcomes in ClickHouse."""

    __tablename__ = "broadcasts"

    id: Optional[int] = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="users.id", index=True)
    waba_id: Optional[str] = Field(default=None, index=True)

    name: str
    template_id: int = Field(foreign_key="templates.id", index=True)
    # Snapshotted so the history still reads correctly if the template is
    # later deleted upstream — the row it points at becomes a tombstone.
    template_name: str
    language: str
    category: str

    # Optional follow-up: sent 24 hours after this broadcast completes, to whoever got it and
    # hasn't replied. It runs as its own broadcast, with reminder_of pointing back here.
    reminder_template_id: Optional[int] = Field(default=None, foreign_key="templates.id")
    reminder_variables: Optional[dict] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    reminder_of: Optional[int] = Field(default=None, foreign_key="broadcasts.id", index=True)

    # Who to send to. NULL only on rows from before uploads existed.
    upload_id: Optional[int] = Field(default=None, foreign_key="uploads.id", index=True)

    # header/body/buttons mappings: contact.<field> resolves from the upload row first, then the
    # contact; other values are literals.
    variables: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))

    # Written by the broadcast's workflow, for the UI: QUEUED, SENDING, WAITING (backing off),
    # PAUSED, COMPLETED, FAILED or CANCELLED. Separate from recipient delivery.
    status: str = Field(default="QUEUED", index=True)
    # Why it is FAILED, PAUSED or WAITING, for the user; any status written without one clears it.
    status_reason: Optional[str] = None
    # When it starts (a schedule or a reminder's delay), or when a WAITING broadcast retries.
    run_after: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    # Sending number snapshotted at creation. NULL sends from the connected number.
    phone_number_id: Optional[str] = None
    # Over Meta's daily limit: "wait" until there is room for everyone, or "skip": send to as many
    # as fit now and mark the rest SKIPPED.
    on_limit: str = "wait"
    total: int = Field(default=0)

    # Last contact ID taken; compare-and-set progress prevents workers taking the same contact
    # twice.
    taken_through: int = Field(default=0)
    # Taken contacts with unrecorded outcomes; crash recovery marks them UNKNOWN instead of
    # automatically resending.
    in_flight: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]"))
    # Contacts Meta refused with a rate limit: not sent, so sent again first.
    retry: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]"))
    # Unique per-owner create key; repeated POSTs return the existing broadcast to prevent duplicate
    # sends.
    request_key: Optional[str] = None

    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    completed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


def blocks(marketing: bool):
    """Opt-out rows that stop a send: any suppression, plus Meta's marketing stop for marketing."""
    return or_(OptOut.suppressed, OptOut.marketing_stopped) if marketing else OptOut.suppressed

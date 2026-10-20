from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from modules.templates.model import utcnow


class Broadcast(SQLModel, table=True):
    """One send of one approved template to a list of contacts.

    Meta has no broadcast object — this row exists purely on our side, to give
    a fan-out of per-recipient sends a single thing to name, watch and report
    on. It sends to everyone in one upload, in contact id order; what happened
    to each message is in ClickHouse's message_events, never counted here. See
    docs/Messaging/upload-based-sending.md.
    """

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

    # Who to send to. NULL only on rows from before uploads existed.
    upload_id: Optional[int] = Field(default=None, foreign_key="uploads.id", index=True)

    # {"header": {"1": "contact.name", "media": "https://..."},
    #  "body":   {"1": "contact.name", "2": "50%"},
    #  "buttons":{"0": "SUMMER50"}}
    # A value starting with "contact." is resolved per recipient, from the
    # upload's row first; anything else is a literal sent to everyone. See
    # modules/broadcasts/payload.py.
    variables: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))

    # QUEUED -> SENDING -> COMPLETED, or FAILED if the fan-out itself broke.
    # PAUSED and CANCELLED are set by an operator only. A rate limit puts the
    # broadcast back to QUEUED with a later run_after rather than failing it.
    # A recipient Meta refused does not fail the broadcast; it fails itself.
    status: str = Field(default="QUEUED", index=True)
    # When the worker may pick this up. A future value is either a schedule or
    # a rate-limit backoff — one column, because both just mean "not yet".
    run_after: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    # The WhatsApp number this broadcast sends from, snapshotted at create.
    # Only one broadcast per number may be SENDING; it is also the RabbitMQ
    # queue key. NULL on rows created before the snapshot existed.
    phone_number_id: Optional[str] = None
    # When a job for this broadcast was last confirmed by RabbitMQ. The
    # scheduler republishes once the broadcast is due again after this.
    published_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # Set while QUEUED in a rate-limit backoff: the number stays this
    # broadcast's, so nothing queued behind it starts first. Cleared on claim.
    sender_hold: bool = Field(default=False)
    lease_generation: int = Field(default=0)
    total: int = Field(default=0)

    # Progress, in place of a send list. Moved only by compare-and-set, so two
    # workers can't take the same contact (sender.py):
    # The last contact id taken from the upload; everyone after it is untouched.
    taken_through: int = Field(default=0)
    # Contacts taken but whose results aren't in ClickHouse yet. Non-empty at
    # the start of a run means the last worker died mid-send: they're recorded
    # as UNKNOWN, never resent automatically.
    in_flight: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]"))
    # Contacts Meta refused with a rate limit: not sent, so sent again first.
    retry: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]"))
    error: Optional[str] = None
    # The client's Idempotency-Key for the create request. Unique per owner,
    # so a double-click or a retried POST returns this broadcast instead of
    # queueing a second send to everyone.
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


class OptOut(SQLModel, table=True):
    """A phone number that asked this WABA to stop broadcasting to it.

    Keyed by number rather than by contact: the same person can sit in several
    users' contact lists, and a STOP reply is to the business, not to one list.
    """

    __tablename__ = "opt_outs"
    __table_args__ = (UniqueConstraint("waba_id", "phone"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    waba_id: Optional[str] = Field(default=None, index=True)
    # Digits only, country code first, as contacts.phone_digits.
    phone: str = Field(index=True)
    # "keyword" (a STOP reply) or "manual" (toggled in the contacts list).
    source: str = "keyword"
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )

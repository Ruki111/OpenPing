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
    on. Delivery counts are derived from broadcast_recipients rather than kept
    here: a denormalized counter and a webhook that can arrive twice do not
    survive contact with each other.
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

    # {"header": {"1": "contact.name", "media": "https://..."},
    #  "body":   {"1": "contact.name", "2": "50%"},
    #  "buttons":{"0": "SUMMER50"}}
    # A value starting with "contact." is resolved per recipient; anything
    # else is a literal sent to everyone. See modules/broadcasts/payload.py.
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
    # False only on broadcasts that predate the analytics outbox: their
    # recipients' statuses are copied to ClickHouse once, then this is set.
    # New broadcasts write events as they happen, so they start True.
    history_backfilled: bool = Field(default=True)
    # Set by close-out once ClickHouse holds this broadcast's final state and
    # matches PostgreSQL. Its recipient rows are then deleted here, and every
    # read of them goes to ClickHouse. See modules/analytics/closeout.py.
    closed_out_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    total: int = Field(default=0)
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


class BroadcastRecipient(SQLModel, table=True):
    """One template message to one phone number.

    Written up front as PENDING so a broadcast interrupted mid-fan-out can say
    exactly who was reached and who was not, rather than leaving the gap to be
    inferred from a count.
    """

    __tablename__ = "broadcast_recipients"

    id: Optional[int] = Field(default=None, primary_key=True)
    broadcast_id: int = Field(foreign_key="broadcasts.id", index=True)
    # Nullable: deleting a contact must not erase the record of having
    # messaged them.
    contact_id: Optional[int] = Field(default=None, foreign_key="contacts.id")
    name: Optional[str] = None
    # Digits only, country code included — what Meta's `to` field wants.
    phone: str = Field(index=True)

    # PENDING -> IN_FLIGHT -> SENT -> DELIVERED -> READ; FAILED until a
    # stronger delivery receipt arrives, or SKIPPED before an opted-out send.
    status: str = Field(default="PENDING", index=True)
    # Meta's wamid. The join key for every delivery status webhook, which is
    # the only thing that ever moves a row past SENT.
    message_id: Optional[str] = Field(default=None, index=True)
    error_code: Optional[int] = None
    error: Optional[str] = None

    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class DeliveryReceipt(SQLModel, table=True):
    """Latest webhook status per wamid, kept even if it beats the sender's commit."""

    __tablename__ = "delivery_receipts"

    message_id: str = Field(primary_key=True)
    waba_id: str = Field(index=True)
    status: str
    error_code: Optional[int] = None
    error: Optional[str] = None
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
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
    # Digits only, as on BroadcastRecipient.phone.
    phone: str = Field(index=True)
    # "keyword" (a STOP reply) or "manual" (toggled in the contacts list).
    source: str = "keyword"
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )

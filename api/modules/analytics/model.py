from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column, DateTime
from sqlmodel import Field, SQLModel

from modules.templates.model import utcnow

# What the sender's own outcomes are called in message_events. IN_FLIGHT
# after a send means Meta may or may not have it: UNKNOWN, so dashboard
# counts show it as the UI always has. PENDING is not an outcome.
SENDER_EVENTS = {"SENT": "ACCEPTED", "FAILED": "FAILED", "SKIPPED": "SKIPPED", "IN_FLIGHT": "UNKNOWN"}
# Meta statuses kept in message_events, including `played`, which the
# PostgreSQL recipient status ignores.
WEBHOOK_EVENTS = {"sent": "SENT", "delivered": "DELIVERED", "read": "READ", "played": "PLAYED", "failed": "FAILED"}
# message_events.status_rank: the same order as broadcasts/delivery.py, so
# ClickHouse and PostgreSQL agree on a recipient's status. Anything else is 0.
RANKS = {"ACCEPTED": 1, "SENT": 1, "FAILED": 2, "DELIVERED": 3, "READ": 4, "PLAYED": 4}


class AnalyticsOutbox(SQLModel, table=True):
    """One message event waiting to be copied into ClickHouse.

    Written in the same transaction as the PostgreSQL change it describes,
    so a crash can't keep one and lose the other. The relay deletes each row
    once ClickHouse has it. See docs/Messaging/clickhouse-decision.md.
    """

    __tablename__ = "analytics_outbox"

    id: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, primary_key=True, autoincrement=True)
    )
    # Set by the sender. Webhooks only know the wamid; the relay resolves it.
    recipient_id: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    message_id: Optional[str] = None
    waba_id: str
    status: str
    source: str  # 'api' or 'webhook'
    # Meta's timestamp for webhooks; the sender's clock otherwise.
    event_ts: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    received_ts: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    error_code: Optional[int] = None
    error: Optional[str] = None
    pricing_category: Optional[str] = None

"""Serialize sender/webhook reconciliation on one durable row per message."""

from sqlalchemy import and_, case, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast, BroadcastRecipient, DeliveryReceipt
from modules.templates.model import utcnow

# A confirmed delivery is stronger evidence than a reordered failure. A
# failure in turn must not be undone by a late acceptance-only event.
PRIORITY = {"SENT": 1, "FAILED": 2, "DELIVERED": 3, "READ": 4}


def priority(column):
    return case(PRIORITY, value=column, else_=0)


async def record_status(
    session: AsyncSession, *, message_id: str, waba_id: str, status: str,
    error_code: int | None = None, error: str | None = None,
) -> dict | None:
    """Upsert and lock the receipt before touching any recipient row.

    Both the sender and webhook take this same row lock. A callback arriving
    before the send transaction is committed is retained; simultaneous status
    changes can only advance. No application-level read/modify/write race.
    """
    statement = insert(DeliveryReceipt).values(
        message_id=message_id, waba_id=waba_id, status=status,
        error_code=error_code, error=error, updated_at=utcnow(),
    )
    statement = statement.on_conflict_do_update(
        index_elements=[DeliveryReceipt.message_id],
        set_={
            "status": statement.excluded.status,
            "error_code": statement.excluded.error_code,
            "error": statement.excluded.error,
            "updated_at": statement.excluded.updated_at,
        },
        where=and_(
            DeliveryReceipt.waba_id == statement.excluded.waba_id,
            priority(statement.excluded.status) > priority(DeliveryReceipt.status),
        ),
    )
    await session.execute(statement)
    # A conflict whose WHERE is false still holds the row lock. Read columns
    # directly so an ORM identity cached earlier cannot return stale status.
    receipt = (
        await session.execute(
            select(
                DeliveryReceipt.message_id, DeliveryReceipt.waba_id,
                DeliveryReceipt.status, DeliveryReceipt.error_code, DeliveryReceipt.error,
            ).where(DeliveryReceipt.message_id == message_id)
        )
    ).mappings().one()
    return dict(receipt) if receipt["waba_id"] == waba_id else None


async def apply_receipt(session: AsyncSession, receipt: dict) -> list[dict]:
    result = await session.execute(
        update(BroadcastRecipient)
        .where(
            BroadcastRecipient.message_id == receipt["message_id"],
            BroadcastRecipient.broadcast_id.in_(
                select(Broadcast.id).where(Broadcast.waba_id == receipt["waba_id"])
            ),
            priority(BroadcastRecipient.status) < PRIORITY[receipt["status"]],
        )
        .values(
            status=receipt["status"], error_code=receipt["error_code"],
            error=receipt["error"], updated_at=utcnow(),
        )
        .returning(BroadcastRecipient.broadcast_id, BroadcastRecipient.message_id, BroadcastRecipient.status)
        .execution_options(synchronize_session=False)
    )
    return [{**dict(row), "field": "messages"} for row in result.mappings()]

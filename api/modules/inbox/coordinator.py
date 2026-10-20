"""Cross-process sender exclusion and a shared, durable per-number rate budget."""
import asyncio
import hashlib
from contextlib import asynccontextmanager
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from modules.db.session import engine
from modules.inbox.model import SenderBudget
from modules.templates.model import utcnow


@asynccontextmanager
async def sender_turn(number, *, wait=False):
    key = int.from_bytes(hashlib.sha256(f"sender:{number}".encode()).digest()[:8], "big", signed=True)
    async with engine.connect() as connection:
        fn = "pg_advisory_lock" if wait else "pg_try_advisory_lock"
        result = await connection.execute(text(f"SELECT {fn}(:key)"), {"key": key})
        held = wait or bool(result.scalar())
        try:
            yield held
        finally:
            if held:
                await asyncio.shield(connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key}))
                await connection.commit()


async def acquire(number, rate):
    async with AsyncSession(engine, expire_on_commit=False) as session:
        now = utcnow()
        await session.execute(insert(SenderBudget).values(phone_number_id=number, next_at=now).on_conflict_do_nothing())
        budget = (await session.exec(select(SenderBudget).where(SenderBudget.phone_number_id == number).with_for_update())).one()
        slot = max(now, budget.next_at, budget.blocked_until or now)
        budget.next_at = slot + timedelta(seconds=1 / rate)
        session.add(budget)
        await session.commit()
    wait = (slot - utcnow()).total_seconds()
    if wait > 0:
        await asyncio.sleep(wait)


async def block(number, until):
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await session.execute(insert(SenderBudget).values(phone_number_id=number, next_at=utcnow()).on_conflict_do_nothing())
        budget = (await session.exec(select(SenderBudget).where(SenderBudget.phone_number_id == number).with_for_update())).one()
        budget.blocked_until = max(until, budget.blocked_until or until)
        session.add(budget)
        await session.commit()

"""Cross-process sender exclusion: one process sends from a number at a time."""
import asyncio
import hashlib
from contextlib import asynccontextmanager

from sqlalchemy import text
from modules.db.session import engine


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


"""Startup encrypts stored WhatsApp credentials, moves them to a changed key, and stops on a wrong one.

Runs init_db against a real Postgres. Deletes every WhatsApp connection in it, so it only runs on
a database named openping_tests_*.

    docker compose up -d db
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_credentials \
      uv run python -m tests.whatsapp.test_stored_credentials

Skips with exit 0 only if the database server is unreachable.
"""

import asyncio
import sys
from contextlib import contextmanager
from unittest.mock import patch

from cryptography.fernet import MultiFernet
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import security
from app.core.db import engine, init_db
from app.core.settings import PUBLIC_CREDENTIALS_KEYS, settings
from app.core.whatsapp_connection import get_connection
from app.models.whatsapp import WhatsAppConnection

PLAIN = ("plain-token", "plain-secret")


@contextmanager
def keys(current: str, *old: str):
    """What security.py builds at import from these settings."""
    ring = [security._key(value) for value in (current, *old, *PUBLIC_CREDENTIALS_KEYS)]
    with patch.object(security, "_current_key", ring[0]), patch.object(security, "_fernet", MultiFernet(ring)), \
            patch.object(settings, "credentials_encryption_key", current):
        yield


async def cells() -> tuple[str, str]:
    async with engine.begin() as conn:
        return tuple((await conn.execute(text("SELECT access_token, app_secret FROM whatsapp_connections"))).one())


async def store(token: str, secret: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE whatsapp_connections SET access_token = :t, app_secret = :s"), {"t": token, "s": secret})


async def read() -> tuple[str, str]:
    async with AsyncSession(engine) as session:
        row = await get_connection(session)
        return row.access_token, row.app_secret


async def checks(fail) -> None:
    with keys("first-key"):
        async with AsyncSession(engine) as session:
            session.add(WhatsAppConnection(waba_id="1", phone_number_id="2", access_token=PLAIN[0],
                                           app_secret=PLAIN[1], webhook_verify_token="verify"))
            await session.commit()
        if not all(map(security.is_encrypted, await cells())):
            fail("a saved connection should be encrypted in the database")

        await store(*PLAIN)
        await init_db()
        encrypted = await cells()
        if not all(map(security.is_encrypted, encrypted)) or await read() != PLAIN:
            fail("startup should encrypt a plain row and keep its values")
        await init_db()
        if await cells() != encrypted:
            fail("a second startup should leave an encrypted row alone")

        await store(encrypted[0], PLAIN[1])
        await init_db()
        if not all(map(security.is_encrypted, await cells())) or await read() != PLAIN:
            fail("startup should finish a half-encrypted row")
        await store(PLAIN[0], "")
        await init_db()
        if (await cells())[1] != "" or await read() != (PLAIN[0], ""):
            fail("an empty app secret should stay empty")
        await store(*encrypted)

    with keys("second-key"):
        try:
            await init_db()
            fail("a wrong key should stop startup")
        except RuntimeError as error:
            if "CREDENTIALS_ENCRYPTION_OLD_KEYS" not in str(error):
                fail(f"the error should say how to recover: {error}")
        if await cells() != encrypted:
            fail("a wrong key should leave the row as it was")

    with keys("second-key", "first-key"):
        await init_db()
    with keys("second-key"):
        await init_db()
        if await read() != PLAIN:
            fail("after one start with the old key listed, the new key should be enough")

    for public in PUBLIC_CREDENTIALS_KEYS:
        with keys(public):
            await store(*PLAIN)
            with patch("app.core.db.logger.warning") as warning:
                await init_db()
            if not warning.called:
                fail(f"startup should warn about the public key {public!r}")
        with keys("own-key"):
            before = await cells()
            with patch("app.core.db.logger.warning") as warning:
                await init_db()
            if await read() != PLAIN or await cells() == before or any(map(security.needs_encrypting, await cells())):
                fail(f"setting a key should move credentials off the public key {public!r}")
            if warning.called:
                fail("a key of your own should not warn")


async def run() -> int:
    name = make_url(settings.database_url).database or ""
    if not name.startswith("openping_tests_"):
        print(f"Refusing to run on {name!r}: use a database named openping_tests_*.")
        return 1
    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0

    failures: list[str] = []

    async def clear() -> None:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM whatsapp_connections"))

    await clear()
    try:
        await checks(failures.append)
    finally:
        await clear()

    for line in failures:
        print("FAIL", line)
    print(f"Stored credentials: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

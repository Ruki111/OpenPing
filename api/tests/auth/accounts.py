"""Accounts for the auth checks: inserted directly, with a per-run random password, and removed
by email prefix when the run ends."""

import secrets
from uuid import uuid4

from sqlalchemy import text as sql_text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import create_access_token, hash_password
from app.models.users import User
from app.repositories.sessions import SessionRepository

RUN = uuid4().hex[:8]
PASSWORD = secrets.token_urlsafe(24)


def email(name: str, prefix: str) -> str:
    return f"{prefix}-{name}-{RUN}@openping.local"


async def create(*emails: str) -> list[str]:
    from app.core.db import engine

    ids = []
    async with AsyncSession(engine) as session:
        for address in emails:
            user = User(
                first_name="Siddhant",
                last_name="Rao",
                phone={"country_code": "91", "number": "98765 43210"},
                org_name="Acme Store",
                address={"country": "IN", "postal_code": "560038", "address_line_1": "42 2nd Cross"},
                email=address,
                password=hash_password(PASSWORD),
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            ids.append(user.id)
    return ids


async def login_cookie(user_id: str) -> str:
    """A cookie for a device signed in to this account, with the session row it names."""
    from app.core.db import engine

    async with AsyncSession(engine) as session:
        row = await SessionRepository(session).create(user_id, "Tests", "computer")
    return create_access_token(user_id, row.id)


async def remove(prefix: str) -> None:
    from app.core.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text("DELETE FROM users WHERE email LIKE :pattern"), {"pattern": f"{prefix}-%-{RUN}@openping.local"}
        )

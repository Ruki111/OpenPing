"""Editing your own profile: name, phone and the address you sign in with.

Runs the real routes and middleware against a real Postgres. Rows it creates are removed at the end, and the accounts it makes are inserted directly
with a per-run random password.

    docker compose up -d db
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
      .venv/bin/python -m tests.auth.test_profile

Skips with exit 0 only if the database is unreachable.
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta

import httpx
import jwt

from app.core.settings import settings
from tests.auth import accounts

ME = accounts.email("me", "profile")
OTHER = accounts.email("other", "profile")
PASSWORD = accounts.PASSWORD
RUN = accounts.RUN


def edit(**changes) -> dict:
    return {"first_name": "Siddhant", "last_name": "Rao", "email": ME, "phone": "+91 98765 43210", **changes}


async def checks(client: httpx.AsyncClient, fail) -> None:
    me = (await client.get("/auth/me")).json()
    if me.get("created_at") is None or me.get("phone") != {"country_code": "91", "number": "98765 43210"}:
        fail(f"me is missing the account's phone or join date: {me}")
    if any(key in me for key in ("email_verified", "phone_verified", "pending_email")):
        fail(f"a self-hosted install verifies nothing, so me shouldn't mention it: {me}")

    response = await client.patch("/auth/me", json=edit(first_name="  Sid  ", last_name="Rao Jr", phone="+44 20 7946 0958"))
    saved = response.json()
    if response.status_code != 200 or saved["first_name"] != "Sid" or saved["last_name"] != "Rao Jr":
        fail(f"rename: {response.status_code} {response.text[:200]}")
    if saved.get("phone") != {"country_code": "44", "number": "20 7946 0958"}:
        fail(f"a new phone number should be saved: {saved}")

    response = await client.patch("/auth/me", json=edit(first_name="Sid", last_name="Rao Jr", phone="+44 20 7946 0958"))
    if response.status_code != 200 or response.json().get("phone") != saved["phone"]:
        fail("saving the same phone again should change nothing")

    for label, body in {
        "blank first name": edit(first_name="   "),
        "bad email": edit(email="not-an-email"),
        "phone without country code": edit(phone="98765 43210"),
        "phone too short": edit(phone="+91 123"),
        "phone with letters": edit(phone="+91 98765 abcde"),
        "name too long": edit(first_name="x" * 121),
    }.items():
        response = await client.patch("/auth/me", json=body)
        if response.status_code != 422:
            fail(f"{label}: expected 422, got {response.status_code}")

    # The sign-in address changes straight away.
    changed = f"profile-me2-{RUN}@openping.local"
    response = await client.patch("/auth/me", json=edit(email=changed))
    if response.status_code != 200 or response.json()["email"] != changed:
        fail(f"email change: {response.status_code} {response.text[:200]}")
    if (await client.get("/auth/me")).json()["email"] != changed:
        fail("the new email did not stick")

    response = await client.patch("/auth/me", json=edit(email=OTHER))
    if response.status_code != 409:
        fail(f"an address another account uses: expected 409, got {response.status_code}")

    signed_in = await client.post("/auth/login", json={"email": changed, "password": PASSWORD})
    if signed_in.status_code != 200:
        fail(f"signing in with the new address: {signed_in.status_code}")

    # A magic link (EE still sends them) carries no session id; it must never pass as a sign-in cookie.
    magic = jwt.encode({"sub": me["id"], "purpose": "verify_email", "exp": datetime.now(UTC) + timedelta(hours=1)},
                       settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    linked = httpx.AsyncClient(transport=client._transport, base_url="http://tests", cookies={settings.jwt_cookie_name: magic})
    if (await linked.get("/auth/me")).status_code != 401:
        fail("a magic-link token must not work as a session cookie")
    await linked.aclose()

    anonymous = await httpx.AsyncClient(transport=client._transport, base_url="http://tests").patch("/auth/me", json=edit())
    if anonymous.status_code != 401:
        fail(f"editing without signing in should be 401, got {anonymous.status_code}")


async def run() -> int:
    from app import main
    from app.core.db import init_db

    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0

    failures: list[str] = []
    await accounts.create(ME, OTHER)
    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://tests") as client:
            response = await client.post("/auth/login", json={"email": ME, "password": PASSWORD})
            if response.status_code != 200:
                failures.append(f"login: {response.status_code} {response.text[:200]}")
            else:
                await checks(client, failures.append)
    finally:
        await accounts.remove("profile")

    for line in failures:
        print("FAIL", line)
    print(f"Profile: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

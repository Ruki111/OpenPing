"""Changing your password from Settings.

Runs the real routes and middleware against a real Postgres. Accounts are inserted directly with
a per-run random password and removed at the end.

    docker compose up -d db
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
      .venv/bin/python -m tests.auth.test_password

Skips with exit 0 only if the database is unreachable.
"""

import asyncio
import sys

import httpx

from tests.auth import accounts

ME = accounts.email("me", "password")
NEW = "A-new-passphrase-2026"


async def checks(client: httpx.AsyncClient, fail) -> None:
    before = (await client.get("/auth/me")).json()
    if before.get("password_changed_at") is not None:
        fail(f"an account that never changed its password should say so: {before.get('password_changed_at')}")

    def change(current=accounts.PASSWORD, new=NEW):
        return client.post("/auth/change-password", json={"current_password": current, "new_password": new})

    wrong = await change(current="not-my-password")
    if wrong.status_code != 400 or "current password" not in wrong.text:
        fail(f"a wrong current password: expected 400 naming it, got {wrong.status_code} {wrong.text[:200]}")

    same = await change(new=accounts.PASSWORD)
    if same.status_code != 400:
        fail(f"reusing the current password: expected 400, got {same.status_code}")

    short = await change(new="short")
    if short.status_code != 422:
        fail(f"a short password: expected 422, got {short.status_code}")

    long = await change(new="x" * 73)
    if long.status_code != 422:
        fail(f"a password over bcrypt's limit: expected 422, got {long.status_code}")

    if (await client.get("/auth/me")).json().get("password_changed_at") is not None:
        fail("a refused change should leave the account as it was")

    # Already signed in elsewhere; a successful change must kick that device out.
    other = httpx.AsyncClient(transport=client._transport, base_url="http://tests")
    if (await other.post("/auth/login", json={"email": ME, "password": accounts.PASSWORD})).status_code != 200:
        fail("could not sign in on a second device")
    if (await other.get("/auth/me")).status_code != 200:
        fail("the second device should be signed in before the change")

    done = await change()
    if done.status_code != 200:
        fail(f"changing the password: {done.status_code} {done.text[:200]}")

    after = (await client.get("/auth/me")).json()
    if after.get("password_changed_at") is None:
        fail("the change should be recorded")
    if (await client.get("/auth/me")).status_code != 200:
        fail("changing the password should not sign this device out")
    if (await other.get("/auth/me")).status_code != 401:
        fail("every other device should be signed out when the password changes")
    await other.aclose()

    async with httpx.AsyncClient(transport=client._transport, base_url="http://tests") as fresh:
        old = await fresh.post("/auth/login", json={"email": ME, "password": accounts.PASSWORD})
        if old.status_code != 401:
            fail(f"the old password should stop working, got {old.status_code}")
        new = await fresh.post("/auth/login", json={"email": ME, "password": NEW})
        if new.status_code != 200:
            fail(f"the new password should sign in, got {new.status_code}")

        signed_out = await httpx.AsyncClient(transport=client._transport, base_url="http://tests").post(
            "/auth/change-password", json={"current_password": NEW, "new_password": "Another-one-2026"}
        )
        if signed_out.status_code != 401:
            fail(f"changing a password without signing in should be 401, got {signed_out.status_code}")


async def run() -> int:
    from app import main
    from app.core.db import init_db

    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0

    failures: list[str] = []
    await accounts.create(ME)
    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://tests") as client:
            response = await client.post("/auth/login", json={"email": ME, "password": accounts.PASSWORD})
            if response.status_code != 200:
                failures.append(f"login: {response.status_code} {response.text[:200]}")
            else:
                await checks(client, failures.append)
    finally:
        await accounts.remove("password")

    for line in failures:
        print("FAIL", line)
    print(f"Password: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

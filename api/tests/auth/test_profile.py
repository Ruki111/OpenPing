"""Editing your own profile: name, phone and the address you sign in with.

Runs the real routes and middleware against a real Postgres; the only stub is the outgoing
email. Rows it creates are removed at the end, and the accounts it makes are inserted directly
with a per-run random password.

    docker compose up -d db
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
      .venv/bin/python -m tests.auth.test_profile

Skips with exit 0 only if the database is unreachable.
"""

import asyncio
import sys

import httpx

from app.core.security import create_email_verification_token
from app.core.settings import settings
from tests.auth import accounts

ME = accounts.email("me", "profile")
OTHER = accounts.email("other", "profile")
PASSWORD = accounts.PASSWORD
RUN = accounts.RUN


def edit(**changes) -> dict:
    return {"first_name": "Siddhant", "last_name": "Rao", "email": ME, "phone": "+91 98765 43210", **changes}


async def checks(client: httpx.AsyncClient, ids: list[str], fail) -> None:
    me = (await client.get("/auth/me")).json()
    if me.get("created_at") is None or me.get("phone") != {"country_code": "91", "number": "98765 43210"}:
        fail(f"me is missing the account's phone or join date: {me}")
    if me.get("pending_email") is not None or me.get("email_verified") is not True:
        fail(f"me has the wrong email state: {me}")

    response = await client.patch("/auth/me", json=edit(last_name="Rao Sr"))
    if response.status_code != 200 or response.json().get("phone_verified") is not True:
        fail("changing only a name should leave a verified phone verified")

    response = await client.patch("/auth/me", json=edit(first_name="  Sid  ", last_name="Rao Jr", phone="+44 20 7946 0958"))
    saved = response.json()
    if response.status_code != 200 or saved["first_name"] != "Sid" or saved["last_name"] != "Rao Jr":
        fail(f"rename: {response.status_code} {response.text[:200]}")
    if saved.get("phone") != {"country_code": "44", "number": "20 7946 0958"} or saved.get("phone_verified") is not False:
        fail(f"a new phone number should be saved and need verifying again: {saved}")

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

    # Signing-in address, with verification off: it changes straight away.
    settings.email_verification_required = False
    if (await client.get("/auth/me")).json().get("email_change_needs_confirmation") is not False:
        fail("with verification off, an email change shouldn't need confirming")
    changed = f"profile-me2-{RUN}@openping.local"
    response = await client.patch("/auth/me", json=edit(email=changed))
    saved = response.json()
    if response.status_code != 200 or saved["email"] != changed or saved["pending_email"] is not None:
        fail(f"email change without verification: {response.status_code} {response.text[:200]}")
    if (await client.get("/auth/me")).json()["email"] != changed:
        fail("the new email did not stick")

    response = await client.patch("/auth/me", json=edit(email=OTHER))
    if response.status_code != 409:
        fail(f"an address another account uses: expected 409, got {response.status_code}")

    # With verification on: the old address stays until the link is clicked.
    settings.email_verification_required = True
    if (await client.get("/auth/me")).json().get("email_change_needs_confirmation") is not True:
        fail("with verification on, an email change needs confirming")
    from app.services import auth as auth_service

    sent: list[tuple] = []
    outcome = {"ok": True}

    async def send(user_id, email, first_name, *, changing=False):
        sent.append((email, changing))
        return outcome["ok"]

    auth_service.send_verification_email = send

    pending = f"profile-me3-{RUN}@openping.local"
    outcome["ok"] = False
    response = await client.patch("/auth/me", json=edit(email=pending, first_name="Changed"))
    if response.status_code != 502:
        fail(f"a failed email should be a 502, got {response.status_code}")
    current = (await client.get("/auth/me")).json()
    if current["first_name"] == "Changed" or current["pending_email"] is not None:
        fail(f"nothing should be saved when the email can't be sent: {current}")

    outcome["ok"] = True
    response = await client.patch("/auth/me", json=edit(email=pending, first_name=current["first_name"]))
    saved = response.json()
    if response.status_code != 200 or saved["email"] != changed or saved["pending_email"] != pending:
        fail(f"email change with verification: {response.status_code} {response.text[:200]}")
    if sent[-1] != (pending, True):
        fail(f"the confirmation should go to the new address, worded as a change: {sent}")

    before_keep = len(sent)
    kept = await client.patch("/auth/me", json=edit(email=pending, first_name="Sid", last_name="Rao Jr"))
    if kept.status_code != 200 or kept.json().get("pending_email") != pending or kept.json().get("first_name") != "Sid":
        fail(f"saving other details should not drop a waiting email change: {kept.text[:200]}")
    if len(sent) != before_keep:
        fail("keeping a waiting address should not send another confirmation email")

    waiting = create_email_verification_token(ids[0], pending)
    cancelled = await client.patch("/auth/me", json=edit(email=changed, first_name="Sid", last_name="Rao Jr"))
    if cancelled.status_code != 200 or cancelled.json().get("pending_email") is not None:
        fail(f"saving the current email again should cancel the waiting change: {cancelled.text[:200]}")
    dead = await client.post("/auth/verify-email", json={"token": waiting})
    if dead.status_code != 400:
        fail(f"a cancelled change's link should stop working, got {dead.status_code}")
    if (await client.get("/auth/me")).json()["email"] != changed:
        fail("cancelling should leave the sign-in address alone")

    # Start again so the confirm path below still runs.
    response = await client.patch("/auth/me", json=edit(email=pending, first_name="Sid", last_name="Rao Jr"))
    if response.status_code != 200 or response.json().get("pending_email") != pending:
        fail(f"starting a new email change: {response.status_code} {response.text[:200]}")

    stale = await client.post("/auth/verify-email", json={"token": create_email_verification_token(ids[0], f"nobody-{RUN}@openping.local")})
    if stale.status_code != 400:
        fail(f"a link for some other address should be refused, got {stale.status_code}")

    confirmed = await client.post("/auth/verify-email", json={"token": create_email_verification_token(ids[0], pending)})
    if confirmed.status_code != 200 or confirmed.json()["user"]["email"] != pending:
        fail(f"confirming the new email: {confirmed.status_code} {confirmed.text[:200]}")
    # Whoever holds the new inbox may not be the account owner (a typo), so the link must not sign in.
    if confirmed.json().get("signed_in") is not False or "set-cookie" in confirmed.headers:
        fail(f"confirming a changed email should not sign in: {confirmed.headers.get('set-cookie')}")
    after = (await client.get("/auth/me")).json()
    if after["email"] != pending or after["pending_email"] is not None or after["email_verified"] is not True:
        fail(f"the confirmed email should be the sign-in address now: {after}")

    reused = await client.post("/auth/verify-email", json={"token": create_email_verification_token(ids[0], pending)})
    if reused.status_code != 400:
        fail(f"the link should only work once, got {reused.status_code}")

    signed_in = await client.post("/auth/login", json={"email": pending, "password": PASSWORD})
    if signed_in.status_code != 200:
        fail(f"signing in with the new address: {signed_in.status_code}")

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
    ids = await accounts.create(ME, OTHER)
    previous = settings.email_verification_required
    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://tests") as client:
            response = await client.post("/auth/login", json={"email": ME, "password": PASSWORD})
            if response.status_code != 200:
                failures.append(f"login: {response.status_code} {response.text[:200]}")
            else:
                await checks(client, ids, failures.append)
    finally:
        settings.email_verification_required = previous
        await accounts.remove("profile")

    for line in failures:
        print("FAIL", line)
    print(f"Profile: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

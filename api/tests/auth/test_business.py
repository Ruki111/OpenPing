"""Editing your business details from Settings.

Runs the real routes and middleware against a real Postgres. Accounts are inserted directly and
removed at the end.

    docker compose up -d db
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
      .venv/bin/python -m tests.auth.test_business

Skips with exit 0 only if the database is unreachable.
"""

import asyncio
import sys

import httpx

from tests.auth import accounts

ME = accounts.email("me", "business")

DETAILS = {
    "org_name": "  Acme   Traders ",
    "org_website": "acmetraders.in",
    "address_line_1": "42, 2nd Cross, Indiranagar",
    "city": "Bengaluru",
    "state": "Karnataka",
    "postal_code": "560038",
    "country": "India",
    "timezone": "Asia/Kolkata",
}


async def checks(client: httpx.AsyncClient, fail) -> None:
    def save(**changes):
        return client.patch("/auth/business", json={**DETAILS, **changes})

    before = (await client.get("/auth/me")).json()
    if before.get("timezone") is not None or before.get("org_website") is not None:
        fail(f"an account that never set these should say so: {before}")

    done = await save()
    if done.status_code != 200:
        fail(f"saving: {done.status_code} {done.text[:200]}")
    after = (await client.get("/auth/me")).json()
    expected = {"org_name": "Acme Traders", "org_website": "acmetraders.in", "timezone": "Asia/Kolkata"}
    for key, value in expected.items():
        if after.get(key) != value:
            fail(f"{key}: expected {value!r}, got {after.get(key)!r}")
    address = after.get("address", {})
    if (address.get("city"), address.get("state"), address.get("postal_code"), address.get("country")) != ("Bengaluru", "Karnataka", "560038", "India"):
        fail(f"the address should be saved: {address}")
    if address.get("address_line_1") != "42, 2nd Cross, Indiranagar":
        fail(f"the street should be saved: {address}")

    for name, body, needle in (
        ("no name", {"org_name": " "}, "business name"),
        ("a one letter name", {"org_name": "A"}, "business name"),
        ("a long name", {"org_name": "x" * 121}, "120"),
        ("a website that isn't one", {"org_website": "not a website"}, "website"),
        ("a time zone that doesn't exist", {"timezone": "Mars/Olympus"}, "time zone"),
    ):
        refused = await save(**body)
        if refused.status_code != 422 or needle not in refused.text.lower():
            fail(f"{name}: expected 422 mentioning {needle!r}, got {refused.status_code} {refused.text[:200]}")
    if (await client.get("/auth/me")).json().get("org_name") != "Acme Traders":
        fail("a refused save should leave the business as it was")

    for site in ("https://acmetraders.in/shop", "www.acme.co.uk"):
        if (await save(org_website=site)).status_code != 200:
            fail(f"{site} should be accepted")

    cleared = await save(org_website="", timezone="", city="", state="")
    if cleared.status_code != 200:
        fail(f"clearing the optional fields: {cleared.status_code}")
    now = (await client.get("/auth/me")).json()
    if now.get("org_website") is not None or now.get("timezone") is not None:
        fail(f"cleared fields should be unset, not empty text: {now.get('org_website')!r} {now.get('timezone')!r}")

    async with httpx.AsyncClient(transport=client._transport, base_url="http://tests") as stranger:
        if (await stranger.patch("/auth/business", json=DETAILS)).status_code != 401:
            fail("editing a business without signing in should be 401")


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
        await accounts.remove("business")

    for line in failures:
        print("FAIL", line)
    print(f"Business: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

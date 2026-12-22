"""Personal access tokens: creating, using, expiring and revoking them, their scopes, and what they can't reach.

Runs the real routes and middleware against a real Postgres.

    docker compose up -d db redis
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
      .venv/bin/python -m tests.auth.test_api_tokens

Skips with exit 0 only if the database is unreachable.
"""

import asyncio
import sys
from uuid import uuid4

import httpx
from sqlalchemy import text as sql_text

from app.core import token_scopes
from tests.auth import accounts

ME = accounts.email("me", "tokens")
OTHER = accounts.email("other", "tokens")


async def sign_in(transport, email: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=transport, base_url="http://tests")
    response = await client.post("/auth/login", json={"email": email, "password": accounts.PASSWORD})
    if response.status_code != 200:
        raise RuntimeError(f"login: {response.status_code} {response.text[:200]}")
    return client


def bearer(transport, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, base_url="http://tests", headers={"Authorization": f"Bearer {token}"})


async def checks(transport, fail) -> None:
    from app.core.db import engine

    browser = await sign_in(transport, ME)
    made = await browser.post("/auth/tokens", json={"name": "  CI   deploys ", "scopes": ["contacts:write", "contacts:read", "contacts:read"]})
    if made.status_code != 201 or not made.json()["token"].startswith("op_pat_") or made.json()["name"] != "CI deploys":
        fail(f"creating a token: {made.status_code} {made.text[:200]}")
    token, token_id = made.json()["token"], made.json()["id"]

    page = (await browser.get("/auth/tokens")).json()
    listed = page["tokens"]
    if listed[0]["scopes"] != ["contacts:read", "contacts:write"] or [s["key"] for s in page["scopes"]] != list(token_scopes.KEYS):
        fail(f"the list should show each token's scopes and the ones to pick from: {page}")
    if len(listed) != 1 or "token" in listed[0] or listed[0]["hint"] != token[:12]:
        fail(f"the list should show a hint, never the token: {listed}")
    async with engine.begin() as conn:
        stored = await conn.scalar(sql_text("SELECT token_hash FROM api_tokens WHERE id = :id"), {"id": token_id})
    if stored == token or token in str(stored):
        fail("only the token's hash should be stored")

    sdk = bearer(transport, token)
    me = await sdk.get("/auth/me")
    if me.status_code != 200 or me.json()["email"] != ME:
        fail(f"a token should act as its owner: {me.status_code} {me.text[:200]}")
    if "Cross-site" in (await sdk.post("/broadcasts", headers={"Origin": "https://attacker.test"}, json={})).text:
        fail("a token isn't a cookie, so another site's Origin shouldn't matter")
    if (await sdk.get("/contacts")).status_code != 200:
        fail("a token should reach the API beyond /auth")
    if (await bearer(transport, token).get("/auth/me", headers={"Authorization": f"bearer {token}"})).status_code != 200:
        fail("the Bearer scheme is case-insensitive")
    if (await browser.get("/auth/tokens")).json()["tokens"][0]["last_used_at"] is None:
        fail("using a token should record when it was last used")

    for method, path in (("GET", "/auth/tokens"), ("POST", "/auth/tokens"), ("POST", "/auth/change-password"),
                         ("GET", "/auth/sessions"), ("DELETE", f"/auth/tokens/{token_id}"), ("PATCH", "/auth/me"),
                         ("GET", "/whatsapp/connection"), ("PUT", "/whatsapp/connection"), ("DELETE", "/whatsapp/connection"),
                         ("POST", "/whatsapp/embedded-signup"), ("GET", "/flows"), ("POST", "/templates"), ("GET", "/no-such-route")):
        if (await sdk.request(method, path, json={})).status_code != 403:
            fail(f"a token must not reach {method} {path}")

    for wrong in ("op_pat_" + "x" * 43, "not-a-token", ""):
        if (await bearer(transport, wrong).get("/auth/me")).status_code != 401:
            fail(f"a wrong token {wrong[:10]!r} should be 401")
    if (await browser.post("/auth/tokens", json={"name": " ", "scopes": ["contacts:read"]})).status_code != 422:
        fail("a token needs a name")
    if (await browser.post("/auth/tokens", json={"name": "x", "scopes": ["contacts:read"], "expires_in_days": 0})).status_code != 422:
        fail("expiry is 1 to 365 days")

    for scopes in ([], ["contacts:delete"], None):
        if (await browser.post("/auth/tokens", json={"name": "x", "scopes": scopes})).status_code != 422:
            fail(f"a token needs scopes that exist, not {scopes}")

    # Each token against one route per scope: only its own answers.
    probes = {"contacts:read": ("GET", "/contacts"), "contacts:write": ("POST", "/contacts"), "templates:read": ("GET", "/templates"),
              "broadcasts:read": ("GET", "/broadcasts"), "broadcasts:write": ("POST", "/broadcasts"),
              "inbox:read": ("GET", "/inbox/conversations"), "inbox:write": ("POST", "/inbox/conversations")}
    if set(probes) != set(token_scopes.KEYS):
        fail("probe every scope")
    for scope in probes:
        one = (await browser.post("/auth/tokens", json={"name": scope, "scopes": [scope]})).json()
        client = bearer(transport, one["token"])
        if (await client.get("/auth/me")).status_code != 200:
            fail(f"{scope}: any token may ask who it is")
        for other, (method, path) in probes.items():
            refused = (await client.request(method, path, json={})).text == f'{{"detail":"This token needs the {other} scope"}}'
            if refused == (other == scope):
                fail(f"a {scope} token on {method} {path}: refused={refused}")
        await browser.delete(f"/auth/tokens/{one['id']}")

    stranger = await sign_in(transport, OTHER)
    if (await stranger.get("/auth/tokens")).json()["tokens"]:
        fail("one account's tokens should never show another's")
    if (await stranger.delete(f"/auth/tokens/{token_id}")).status_code != 404:
        fail("revoking someone else's token should be 404")
    if (await sdk.get("/auth/me")).status_code != 200:
        fail("a refused revoke must leave the token working")

    short = (await browser.post("/auth/tokens", json={"name": "short", "scopes": ["contacts:read"], "expires_in_days": 1})).json()
    if short["expires_at"] is None or (await bearer(transport, short["token"]).get("/auth/me")).status_code != 200:
        fail(f"an expiring token should work until it expires: {short}")
    async with engine.begin() as conn:
        await conn.execute(sql_text("UPDATE api_tokens SET expires_at = NOW() - INTERVAL '1 second' WHERE id = :id"), {"id": short["id"]})
    if (await bearer(transport, short["token"]).get("/auth/me")).status_code != 401:
        fail("an expired token should be refused")

    if (await browser.delete(f"/auth/tokens/{token_id}")).status_code != 200:
        fail("revoking a token")
    if (await sdk.get("/auth/me")).status_code != 401:
        fail("a revoked token should stop working at once")
    if (await browser.delete(f"/auth/tokens/{token_id}")).status_code != 404:
        fail("revoking the same token twice should be 404")
    if (await browser.delete(f"/auth/tokens/{uuid4()}")).status_code != 404 or (await browser.delete("/auth/tokens/x")).status_code != 422:
        fail("an unknown token should be 404, a malformed ID 422")

    # People make tokens on purpose and revoke them on purpose: a new password signs devices out, not tokens.
    kept = (await browser.post("/auth/tokens", json={"name": "kept", "scopes": ["contacts:read"]})).json()["token"]
    changed = await browser.post("/auth/change-password", json={"current_password": accounts.PASSWORD, "new_password": accounts.PASSWORD + "!"})
    if changed.status_code != 200:
        fail(f"changing the password: {changed.status_code} {changed.text[:200]}")
    if (await bearer(transport, kept).get("/contacts")).status_code != 200:
        fail("a token should outlive a password change")


async def upgrades(transport, fail) -> None:
    """A token from before scopes keeps working after init_db adds them, and only gets them once."""
    from app.core.db import engine, init_db

    browser = await sign_in(transport, OTHER)
    old = (await browser.post("/auth/tokens", json={"name": "old", "scopes": ["contacts:read"]})).json()
    async with engine.begin() as conn:
        await conn.execute(sql_text("ALTER TABLE api_tokens DROP COLUMN scopes"))
    await init_db()
    if (await browser.get("/auth/tokens")).json()["tokens"][0]["scopes"] != list(token_scopes.KEYS):
        fail("a token from before scopes should get every scope")
    if (await bearer(transport, old["token"]).delete("/whatsapp/connection")).status_code != 403:
        fail("…but not the WhatsApp connection")
    async with engine.begin() as conn:
        await conn.execute(sql_text("UPDATE api_tokens SET scopes = '[]' WHERE id = :id"), {"id": old["id"]})
    await init_db()
    if (await bearer(transport, old["token"]).get("/contacts")).status_code != 403:
        fail("a restart must not hand scopes out again")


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
        await checks(httpx.ASGITransport(app=main.app), failures.append)
        await upgrades(httpx.ASGITransport(app=main.app), failures.append)
    finally:
        await accounts.remove("tokens")

    for line in failures:
        print("FAIL", line)
    print(f"API tokens: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

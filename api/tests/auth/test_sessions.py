"""Where you're signed in: listing devices and signing them out.

Runs the real routes and middleware against a real Postgres, with a client per "device".

    docker compose up -d db redis
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_auth \
      .venv/bin/python -m tests.auth.test_sessions

Skips with exit 0 only if the database is unreachable.
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import jwt
from sqlalchemy import text as sql_text

from app.utils.devices import describe_device
from tests.auth import accounts

ME = accounts.email("me", "sessions")
OTHER = accounts.email("other", "sessions")

MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0"

DEVICES = {
    MAC: ("Mac · Chrome", "computer"),
    IPHONE: ("iPhone · Safari", "phone"),
    WINDOWS: ("Windows · Edge", "computer"),
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36": ("Android phone · Chrome", "phone"),
    "Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0": ("Linux · Firefox", "computer"),
    "curl/8.5.0": ("Unknown device", "computer"),
    "": ("Unknown device", "computer"),
}


async def sign_in(transport, email: str, agent: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=transport, base_url="http://tests", headers={"User-Agent": agent})
    response = await client.post("/auth/login", json={"email": email, "password": accounts.PASSWORD})
    if response.status_code != 200:
        raise RuntimeError(f"login: {response.status_code} {response.text[:200]}")
    return client


async def listed(client: httpx.AsyncClient) -> list[dict]:
    return (await client.get("/auth/sessions")).json()["sessions"]


async def checks(transport, fail) -> None:
    from app.core.db import engine
    from app.core.security import create_access_token, decode_access_token
    from app.core.settings import settings

    for agent, expected in DEVICES.items():
        if describe_device(agent) != expected:
            fail(f"{agent[:40]!r}: expected {expected}, got {describe_device(agent)}")

    mac = await sign_in(transport, ME, MAC)
    seen = await listed(mac)
    if len(seen) != 1 or seen[0]["device"] != "Mac · Chrome" or seen[0]["kind"] != "computer" or not seen[0]["current"]:
        fail(f"one sign-in should list just this device: {seen}")

    phone = await sign_in(transport, ME, IPHONE)
    mine, theirs = await listed(mac), await listed(phone)
    if [row["device"] for row in mine] != ["Mac · Chrome", "iPhone · Safari"] or [row["current"] for row in mine] != [True, False]:
        fail(f"this device should come first and be the only one marked: {mine}")
    if [row["device"] for row in theirs] != ["iPhone · Safari", "Mac · Chrome"]:
        fail(f"each device sees itself first: {theirs}")
    phone_id = theirs[0]["id"]

    own = await mac.delete(f"/auth/sessions/{mine[0]['id']}")
    if own.status_code != 400:
        fail(f"signing out this device from the list should point at Log out, got {own.status_code}")
    if (await mac.delete(f"/auth/sessions/{uuid4()}")).status_code != 404:
        fail("a device that doesn't exist should be 404")
    if (await mac.delete("/auth/sessions/not-an-id")).status_code != 422:
        fail("a malformed ID should be 422")

    stranger = await sign_in(transport, OTHER, WINDOWS)
    if len(await listed(stranger)) != 1:
        fail("one account's devices should never show another's")
    if (await stranger.delete(f"/auth/sessions/{phone_id}")).status_code != 404:
        fail("signing out someone else's device should be 404")
    if (await phone.get("/auth/me")).status_code != 200:
        fail("a refused sign-out must leave the device signed in")

    gone = await mac.delete(f"/auth/sessions/{phone_id}")
    if gone.status_code != 200:
        fail(f"signing out another device: {gone.status_code} {gone.text[:200]}")
    if (await phone.get("/auth/me")).status_code != 401:
        fail("a signed-out device should be refused on its next request")
    if (await mac.get("/auth/me")).status_code != 200 or len(await listed(mac)) != 1:
        fail("signing out another device should leave this one alone")
    if (await mac.delete(f"/auth/sessions/{phone_id}")).status_code != 404:
        fail("signing out the same device twice should be 404")

    tablet = await sign_in(transport, ME, WINDOWS)
    again = await sign_in(transport, ME, IPHONE)
    others = await mac.delete("/auth/sessions")
    if others.status_code != 200 or others.json().get("signed_out") != 2:
        fail(f"signing out everywhere else: {others.status_code} {others.text[:200]}")
    for name, client in (("tablet", tablet), ("again", again)):
        if (await client.get("/auth/me")).status_code != 401:
            fail(f"{name} should be signed out")
    if (await mac.get("/auth/me")).status_code != 200 or len(await listed(mac)) != 1:
        fail("signing out everywhere else should keep this device")
    if (await stranger.get("/auth/me")).status_code != 200:
        fail("signing out everywhere else must not touch another account")

    user_id = (await mac.get("/auth/me")).json()["id"]
    sessionless = httpx.AsyncClient(transport=transport, base_url="http://tests")
    sessionless.cookies.set(settings.jwt_cookie_name, jwt.encode({"sub": user_id, "exp": datetime.now(UTC) + timedelta(hours=1)},
                                                                 settings.jwt_secret_key, algorithm=settings.jwt_algorithm))
    if (await sessionless.get("/auth/me")).status_code != 401:
        fail("a cookie naming no session could never be signed out, so it must be refused")
    forged = httpx.AsyncClient(transport=transport, base_url="http://tests")
    forged.cookies.set(settings.jwt_cookie_name, create_access_token(user_id, str(uuid4())))
    if (await forged.get("/auth/me")).status_code != 401:
        fail("a cookie for a session that doesn't exist should be refused")

    session_id = decode_access_token(mac.cookies[settings.jwt_cookie_name])[1]
    async with engine.begin() as conn:
        await conn.execute(sql_text("UPDATE user_sessions SET last_seen_at = NOW() - INTERVAL '1 hour' WHERE id = :id"), {"id": session_id})
    await mac.get("/auth/me")
    row = [row for row in await listed(mac) if row["current"]][0]
    if row["last_seen_at"] < row["signed_in_at"]:
        fail(f"using the app should refresh when it was last active: {row}")

    async with engine.begin() as conn:
        await conn.execute(sql_text("UPDATE user_sessions SET created_at = NOW() - INTERVAL '2 hours' WHERE id = :id"), {"id": session_id})
    if (await mac.get("/auth/me")).status_code != 401:
        fail("a session older than the login cookie's life should be refused")
    await mac.aclose()
    mac = await sign_in(transport, ME, MAC)
    if len(await listed(mac)) != 1:
        fail("signing in again should clear out sessions that have expired")

    # Five wrong passwords in a minute lock that email until the minute is up, or until a sign-in.
    from app.core.audience import _redis
    from app.services.auth import _attempts_key
    anonymous = httpx.AsyncClient(transport=transport, base_url="http://tests")
    attempt = lambda password: anonymous.post("/auth/login", json={"email": OTHER, "password": password})
    for _ in range(4):
        await attempt("wrong")
    if (await attempt(accounts.PASSWORD)).status_code != 200:
        fail("four wrong passwords should not lock the account")
    for _ in range(5):
        if (await attempt("wrong")).status_code != 401:
            fail("a wrong password should be refused, not locked, until the fifth")
    if (await attempt(accounts.PASSWORD)).status_code != 429:
        fail("five wrong passwords should lock the email for a minute, even for the right one")
    await _redis().delete(_attempts_key(OTHER))
    if (await attempt(accounts.PASSWORD)).status_code != 200:
        fail("the lock should lift once the minute is up")
    burst = await asyncio.gather(*(attempt("wrong") for _ in range(20)))
    if sum(r.status_code == 401 for r in burst) > 5 or sum(r.status_code == 429 for r in burst) < 15:
        fail(f"parallel guesses should still stop at five: {sorted(r.status_code for r in burst)}")
    await _redis().delete(_attempts_key(OTHER))

    # Production cookies are SameSite=None: another site's form posts with them, so Origin decides.
    hostile = {"Origin": "https://attacker.test"}
    if (await mac.delete("/auth/sessions", headers=hostile)).status_code != 403:
        fail("a write from another site's page should be refused")
    if (await mac.get("/auth/sessions", headers=hostile)).status_code != 200:
        fail("a read from another site is harmless; CORS already hides the response")
    if (await mac.delete("/auth/sessions", headers={"Origin": "http://tests"})).status_code != 200:
        fail("a write from our own origin should go through")
    if (await mac.delete("/auth/sessions", headers={"Origin": settings.frontend_url})).status_code != 200:
        fail("a write from the frontend's origin should go through")

    kept = mac.cookies[settings.jwt_cookie_name]
    out = await mac.post("/auth/logout")
    if out.status_code != 200:
        fail(f"logout: {out.status_code}")
    replay = httpx.AsyncClient(transport=transport, base_url="http://tests")
    replay.cookies.set(settings.jwt_cookie_name, kept)
    if (await replay.get("/auth/me")).status_code != 401:
        fail("a cookie copied before logging out should stop working")
    if (await httpx.AsyncClient(transport=transport, base_url="http://tests").post("/auth/logout")).status_code != 200:
        fail("logging out with no cookie should still succeed")
    unauthenticated = await httpx.AsyncClient(transport=transport, base_url="http://tests").get("/auth/sessions")
    if unauthenticated.status_code != 401:
        fail(f"listing devices without signing in should be 401, got {unauthenticated.status_code}")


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
    finally:
        await accounts.remove("sessions")

    for line in failures:
        print("FAIL", line)
    print(f"Sessions: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

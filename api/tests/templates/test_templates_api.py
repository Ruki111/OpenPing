"""End-to-end check of the API routes, against a real Postgres.

Covers what the unit checks cannot: that every template type survives a
create/list round trip, that a delete only clears the local row once Meta has
confirmed it, and that identity survives the middleware. The Graph API is
stubbed — no network, no WABA needed.

    docker compose up -d db
    .venv/bin/python -m tests.templates.test_templates_api

Skips with exit 0 only if the database is unreachable. Rows it creates are
removed at the end; the account it creates has a per-run random password and
is inserted directly rather than through the public signup route.
"""

import asyncio
import secrets
import sys
from uuid import uuid4

import httpx
from sqlalchemy import text as sql_text
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.auth.security import hash_password
from modules.environment_variable_settings import settings
from modules.user.model import User
from modules.user_roles.repository import RoleRepository
from modules.user_roles.service import RoleService
from modules.whatsapp import client as whatsapp

RUN = uuid4().hex[:8]
PASSWORD = secrets.token_urlsafe(24)
# Use a non-Latin-1 name to catch middleware regressions from encoding identity as ASGI headers.
USER = {
    "first_name": "李明",
    "last_name": "Nguyễn",
    "phone": {"country_code": "+91", "number": "9999999999"},
    "org_name": "OpenPing • Tëst",
    "address": {"country": "IN", "postal_code": "560001", "address_line_1": "1 Test St"},
    "email": f"template-tests-{RUN}@openping.local",
}


def name(suffix: str) -> str:
    return f"t{RUN}_{suffix}"


def body(text: str = "Hello there, this is the body.") -> dict:
    return {"text": text, "examples": []}


def payloads() -> dict[str, dict]:
    """One of every template type, shaped the way the builder sends them."""
    return {
        "STANDARD": {
            "name": name("standard"),
            "category": "UTILITY",
            "template_type": "STANDARD",
            "header": {"format": "TEXT", "text": "Order {{1}} update", "example": "A1"},
            "body": {"text": "Hi {{1}}, order {{2}} shipped.", "examples": ["Sid", "A1"]},
            "footer": {"text": "Sent via OpenPing"},
            "buttons": [{"type": "QUICK_REPLY", "text": "Thanks"}],
        },
        "AUTHENTICATION": {
            "name": name("auth"),
            "category": "AUTHENTICATION",
            "template_type": "AUTHENTICATION",
            "authentication": {
                "otp_type": "COPY_CODE",
                "add_security_recommendation": True,
                "code_expiration_minutes": 5,
            },
        },
        "CAROUSEL": {
            "name": name("carousel"),
            "category": "MARKETING",
            "template_type": "CAROUSEL",
            "header": None,
            "body": body("Browse the new range."),
            "footer": None,
            "buttons": [],
            "carousel": [
                {
                    "header": {"format": "IMAGE", "example": "4::a"},
                    "body": body("Card one."),
                    "buttons": [],
                },
                {
                    "header": {"format": "IMAGE", "example": "4::b"},
                    "body": body("Card two."),
                    "buttons": [],
                },
            ],
        },
        "LIMITED_TIME_OFFER": {
            "name": name("lto"),
            "category": "MARKETING",
            "template_type": "LIMITED_TIME_OFFER",
            "body": body("Ends soon, grab it now."),
            "footer": None,
            "limited_time_offer": {"text": "Expiring", "has_expiration": True},
            "buttons": [{"type": "COPY_CODE", "example": "SAVE20"}],
        },
        "CATALOG": {
            "name": name("catalog"),
            "category": "MARKETING",
            "template_type": "CATALOG",
            "header": None,
            "body": body("Browse the full catalog."),
            "footer": {"text": "Tap to open"},
            "buttons": [],
        },
        "MPM": {
            "name": name("mpm"),
            "category": "MARKETING",
            "template_type": "MPM",
            "header": {"format": "TEXT", "text": "This week's picks", "example": None},
            "body": body("Hand-picked for you."),
            "buttons": [],
        },
        "SPM": {
            "name": name("spm"),
            "category": "MARKETING",
            "template_type": "SPM",
            "header": None,
            "body": body("Back in stock."),
            "buttons": [],
        },
        "CALL_PERMISSION_REQUEST": {
            "name": name("call"),
            "category": "UTILITY",
            "template_type": "CALL_PERMISSION_REQUEST",
            "body": body("May we call you about your order?"),
            "buttons": [],
        },
    }


NAMED_TEMPLATE = {
    "name": name("named"),
    "category": "MARKETING",
    "template_type": "STANDARD",
    "parameter_format": "NAMED",
    "message_send_ttl_seconds": 600,
    "body": {
        "text": "Hi {{first_name}}, use {{code}} today.",
        "examples": ["Sid", "SAVE20"],
    },
    "buttons": [{"type": "COPY_CODE", "example": "SAVE20"}],
}


class Stub:
    """Stands in for the Graph API, and records what it was asked to do."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.delete_mode = "ok"
        self.create_fails = False
        self.template_exists = True

    async def get(self, meta_template_id, timeout=None):
        self.calls.append(("get", meta_template_id))
        if not self.template_exists:
            raise whatsapp.MetaApiError(
                404, {"error": {"code": 100, "message": "Object does not exist"}}
            )
        return {"id": meta_template_id, "components": []}

    async def create(self, **kwargs):
        self.calls.append(("create", kwargs))
        if self.create_fails:
            raise whatsapp.MetaApiError(400, {"error": {"code": 100, "message": "Nope."}})
        return {
            "id": f"stub-{RUN}-{len(self.calls)}",
            "status": "PENDING",
            "category": kwargs["category"],
        }

    async def update(self, meta_template_id, **kwargs):
        self.calls.append(("update", meta_template_id, kwargs))
        return {"success": True}

    async def delete(self, template_name, meta_template_id=None):
        self.calls.append(("delete", template_name, meta_template_id))
        if self.delete_mode == "refuse":
            raise whatsapp.MetaApiError(
                400, {"error": {"code": 200, "message": "Insufficient permissions"}}
            )
        if self.delete_mode == "unreachable":
            raise whatsapp.MetaApiError(
                502, {"error": {"message": "Could not reach the Graph API"}}
            )
        if self.delete_mode == "gone":
            raise whatsapp.MetaApiError(
                400, {"error": {"code": 100, "message": "Object does not exist"}}
            )
        return {"success": True}


async def without_meta(client, fail) -> None:
    """No Cloud API credentials: everything stays local, as a DRAFT."""
    ids = {}
    for label, payload in payloads().items():
        response = await client.post("/templates", json=payload)
        if response.status_code != 200:
            fail(f"create {label}: {response.status_code} {response.text[:300]}")
            continue
        template = response.json()["template"]
        ids[label] = template["id"]
        if template["components"].get("type") != label:
            fail(f"create {label}: stored type {template['components'].get('type')!r}")
        if template["status"] != "DRAFT":
            fail(f"create {label}: status {template['status']!r} without credentials")

    if len(ids) != len(payloads()):
        return

    listed = await names_in(client)
    missing = {p["name"] for p in payloads().values()} - listed
    if missing:
        fail(f"list is missing {sorted(missing)}")

    edited = dict(payloads()["STANDARD"], footer={"text": "Edited footer"})
    response = await client.put(f"/templates/{ids['STANDARD']}", json=edited)
    if response.status_code != 200:
        fail(f"edit: {response.status_code} {response.text[:300]}")
    elif response.json()["template"]["components"]["footer"]["text"] != "Edited footer":
        fail("edit did not persist the new footer")

    renamed = dict(edited, name=name("renamed"))
    response = await client.put(f"/templates/{ids['STANDARD']}", json=renamed)
    if response.status_code != 400:
        fail(f"renaming should be refused, got {response.status_code}")

    # A draft never reached Meta, so there is no name to hold and no reason to
    # keep a tombstone: the row goes.
    response = await client.delete(f"/templates/{ids['CATALOG']}")
    if response.status_code != 200:
        fail(f"delete: {response.status_code} {response.text[:200]}")
    if name("catalog") in await names_in(client):
        fail("a deleted draft is still listed")
    if name("catalog") in await names_in(client, status="DELETED"):
        fail("a deleted draft left a tombstone it has no use for")

    response = await client.put(f"/templates/{ids['CATALOG']}", json=payloads()["CATALOG"])
    if response.status_code != 404:
        fail(f"editing a deleted draft should be 404, got {response.status_code}")

    # Components we cannot rebuild must block an edit rather than be dropped
    # from the live template on save.
    from modules.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text(
                "UPDATE templates SET components = components || "
                "'{\"unsupported\": [{\"type\": \"BUTTONS\"}]}'::jsonb "
                "WHERE id = :id"
            ),
            {"id": ids["STANDARD"]},
        )
    response = await client.put(f"/templates/{ids['STANDARD']}", json=edited)
    if response.status_code != 409:
        fail(f"editing around unsupported components should be 409, got {response.status_code}")
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET components = components - 'unsupported' WHERE id = :id"),
            {"id": ids["STANDARD"]},
        )


async def with_meta(client, stub, fail) -> None:
    """Credentials configured: Meta is consulted, and gates the local row."""
    response = await client.post("/templates", json=NAMED_TEMPLATE)
    if response.status_code != 200:
        fail(f"submit: {response.status_code} {response.text[:300]}")
        return

    template = response.json()["template"]
    if template["status"] != "PENDING" or not template["meta_template_id"]:
        fail(f"submit left status={template['status']!r} id={template['meta_template_id']!r}")

    sent = stub.calls[-1][1]
    if sent.get("parameter_format") != "NAMED" or sent.get("message_send_ttl_seconds") != 600:
        fail(f"submit dropped the top-level params: {sent}")
    if "body_text_named_params" not in sent["components"][0].get("example", {}):
        fail(f"named examples were not encoded: {sent['components'][0]}")

    template_id = template["id"]

    # Meta only accepts edits once a template has left review.
    from modules.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='APPROVED' WHERE id=:id"),
            {"id": template_id},
        )

    response = await client.put(
        f"/templates/{template_id}", json=dict(NAMED_TEMPLATE, footer={"text": "New"})
    )
    if response.status_code != 200 or stub.calls[-1][0] != "update":
        fail(f"edit: {response.status_code}, last call {stub.calls[-1][0]}")
    elif response.json()["template"]["status"] != "PENDING":
        fail(f"an edit should re-enter review, got {response.json()['template']['status']!r}")

    # The row outlives our uncertainty: no confirmation from Meta, no deletion.
    for mode, expected in (("refuse", 400), ("unreachable", 502)):
        stub.delete_mode = mode
        response = await client.delete(f"/templates/{template_id}")
        if response.status_code != expected:
            fail(f"delete when Meta {mode}d should be {expected}, got {response.status_code}")
        if NAMED_TEMPLATE["name"] not in await names_in(client):
            fail(f"the row vanished after Meta {mode}d the delete")

    stub.delete_mode = "ok"
    response = await client.delete(f"/templates/{template_id}")
    if response.status_code != 200:
        fail(f"confirmed delete: {response.status_code} {response.text[:200]}")

    # Reusing the name inside the 30-day window explains itself.
    stub.create_fails = True
    response = await client.post("/templates", json=NAMED_TEMPLATE)
    stub.create_fails = False
    if response.status_code != 409:
        fail(f"name reuse should be 409, got {response.status_code}")
    elif "30 days" not in response.json()["detail"]["message"]:
        fail(f"name reuse was not explained: {response.json()['detail']}")

    # Graph code 100 is its catch-all, so "gone" is confirmed with a GET
    # before the row is written off.
    response = await client.post("/templates", json=dict(NAMED_TEMPLATE, name=name("gone")))
    gone_id = response.json()["template"]["id"]
    stub.delete_mode = "gone"

    stub.template_exists = True
    response = await client.delete(f"/templates/{gone_id}")
    if response.status_code != 400:
        fail(f"code 100 while the template still exists should be 400, got {response.status_code}")

    stub.template_exists = False
    response = await client.delete(f"/templates/{gone_id}")
    if response.status_code != 200:
        fail(f"deleting an already-gone template: {response.status_code}")
    stub.template_exists = True

    # Losing the credentials must not let a Meta-backed row be changed here.
    response = await client.post("/templates", json=dict(NAMED_TEMPLATE, name=name("live")))
    live_id = response.json()["template"]["id"]
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='APPROVED' WHERE id=:id"),
            {"id": live_id},
        )
    token, settings.meta_access_token = settings.meta_access_token, ""
    try:
        response = await client.delete(f"/templates/{live_id}")
        if response.status_code != 503:
            fail(f"delete without credentials should be 503, got {response.status_code}")
        response = await client.put(
            f"/templates/{live_id}", json=dict(NAMED_TEMPLATE, name=name("live"))
        )
        if response.status_code != 503:
            fail(f"edit without credentials should be 503, got {response.status_code}")
        if name("live") not in await names_in(client):
            fail("the row vanished while the credentials were missing")
    finally:
        settings.meta_access_token = token


async def names_in(client, status: str | None = None) -> set[str]:
    query = f"/templates?limit=200{f'&status={status}' if status else ''}"
    response = await client.get(query)
    return {t["name"] for t in response.json().get("templates", [])}


async def identity(client, fail) -> None:
    """Identity has to survive the middleware, whatever the name looks like."""
    response = await client.get("/auth/me")
    if response.status_code != 200:
        fail(f"/auth/me: {response.status_code} {response.text[:200]}")
        return
    if response.json().get("first_name") != USER["first_name"]:
        fail(f"/auth/me lost the name: {response.json().get('first_name')!r}")
    if "password" in response.json():
        fail("/auth/me leaked the password hash")

    # bcrypt cannot hash past 72 bytes; neither route may 500 over it.
    long_password = "ю" * 40
    response = await client.post(
        "/auth/login", json={"email": USER["email"], "password": long_password}
    )
    if response.status_code != 401:
        fail(f"login with an over-long password should be 401, got {response.status_code}")

    response = await client.post(
        "/auth/admin-signup",
        json={**USER, "email": f"second-{RUN}@openping.local", "password": long_password},
    )
    if response.status_code not in (403, 422):
        fail(f"signup with an over-long password should be 422/403, got {response.status_code}")

    # Signup is bootstrap-only: this workspace already has an owner.
    response = await client.post(
        "/auth/admin-signup",
        json={**USER, "email": f"third-{RUN}@openping.local", "password": "a-fine-password"},
    )
    if response.status_code != 403:
        fail(f"a second admin signup should be 403, got {response.status_code}")


async def create_owner() -> int:
    """Insert directly: public signup requires an empty workspace and could leave a
    known-password admin behind."""
    from modules.db import engine

    async with AsyncSession(engine) as session:
        role = await RoleService(RoleRepository(session)).get_or_create_admin_role()
        assert role.id is not None
        user = User(
            **USER,
            password=hash_password(PASSWORD),
            role_id=role.id,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        assert user.id is not None
        return user.id


async def cleanup(user_id: int) -> None:
    from modules.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text("DELETE FROM templates WHERE owner_id = :id OR name LIKE :prefix"),
            {"id": user_id, "prefix": f"t{RUN}\\_%"},
        )
        await conn.execute(sql_text("DELETE FROM users WHERE id = :id"), {"id": user_id})


async def run() -> int:
    # The no-Meta cases must stay offline even when a real connection is
    # present in .env or the database. Never submit test templates upstream.
    settings.meta_access_token = ""
    settings.meta_waba_id = ""
    import main
    from modules.whatsapp import connection as whatsapp_connection

    # Handlers read the stored connection per request; pin them to these test settings so a
    # real connection in this database is never loaded.
    async def offline_scope(session):
        return settings.meta_waba_id, settings.meta_phone_number_id, None

    whatsapp_connection.active_scope = offline_scope
    from modules.db import init_db

    try:
        await init_db()
    except OSError as error:
        # Only a connection failure is a skip. A broken migration is a failure,
        # and catching Exception here made every schema error look green.
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0

    failures: list[str] = []
    fail = failures.append
    user_id = await create_owner()

    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://tests"
        ) as client:
            response = await client.post(
                "/auth/login", json={"email": USER["email"], "password": PASSWORD}
            )
            if response.status_code != 200:
                fail(f"login: {response.status_code} {response.text[:200]}")
                raise SystemExit(_report(failures))

            await identity(client, fail)
            await without_meta(client, fail)

            stub = Stub()
            settings.meta_access_token = "stub-token"
            settings.meta_waba_id = f"waba-{RUN}"
            whatsapp.create_message_template = stub.create
            whatsapp.update_message_template = stub.update
            whatsapp.delete_message_template = stub.delete
            whatsapp.get_message_template = stub.get

            await with_meta(client, stub, fail)
    finally:
        await cleanup(user_id)

    return _report(failures)


def _report(failures: list[str]) -> int:
    for line in failures:
        print("FAIL", line)
    print(f"API: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

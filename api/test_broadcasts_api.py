"""End-to-end check of the broadcast routes, against a real Postgres.

Covers the things the payload unit checks cannot: that a broadcast fans out to
one Graph call per recipient, that duplicate numbers are charged for once,
that marketing templates take the Marketing Messages edge, and that a delivery
status webhook lands on the right recipient and only ever moves them forward.

    docker compose up -d db
    PYTHONPATH=. .venv/bin/python test_broadcasts_api.py

Skips with exit 0 only if the database is unreachable. Rows it creates are
removed at the end.
"""

import asyncio
import json
import secrets
import sys
from uuid import uuid4

import httpx
from sqlalchemy import text as sql_text
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.auth.security import hash_password
from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.templates.model import Template
from modules.user.model import User
from modules.user_roles.service import get_or_create_admin_role
from modules.whatsapp import client as whatsapp

RUN = uuid4().hex[:8]
PASSWORD = secrets.token_urlsafe(24)
TEMPLATE_NAME = f"b{RUN}_sale"

USER = {
    "first_name": "Broadcast",
    "last_name": "Tester",
    "phone": {"country_code": "+91", "number": "9999999999"},
    "org_name": "OpenPing Tests",
    "address": {"country": "IN", "postal_code": "560001", "address_line_1": "1 Test St"},
    "email": f"broadcast-tests-{RUN}@openping.local",
}

# Two distinct people and one duplicate of the first, spelled differently.
# The duplicate is the point: it must not produce a second message.
CONTACTS = [
    ("Ada Lovelace", "91", "9876543210"),
    ("Grace Hopper", "91", "9000000001"),
    ("Ada Again", "+91", "98765 43210"),
]

STORED_COMPONENTS = {
    "type": "STANDARD",
    "header": None,
    "body": {"text": "Hi {{1}}, take {{2}} off until Sunday.", "examples": ["Ada", "50%"]},
    "footer": None,
    "buttons": [{"type": "COPY_CODE", "example": "SAVE50"}],
    "authentication": None,
    "carousel": [],
    "limited_time_offer": None,
}

VARIABLES = {
    "header": {},
    "body": {"1": "contact.name", "2": "50%"},
    "buttons": {"0": "SAVE50"},
}


class SendStub:
    """Stands in for the Graph send edge, and records every call."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_for: set[str] = set()
        self.rate_limit_for: set[str] = set()

    async def send(self, *, to, name, language, components=None, marketing=False, client=None, timeout=None):
        self.calls.append(
            {
                "to": to,
                "name": name,
                "language": language,
                "components": components,
                "marketing": marketing,
            }
        )
        if to in self.rate_limit_for:
            raise whatsapp.MetaApiError(
                429, {"error": {"code": 130429, "message": "Rate limit hit"}}
            )
        if to in self.fail_for:
            raise whatsapp.MetaApiError(
                400,
                {"error": {"code": 131026, "message": "Receiver is not a WhatsApp user"}},
            )
        return {
            "messaging_product": "whatsapp",
            "contacts": [{"input": to, "wa_id": to}],
            "messages": [{"id": f"wamid.{RUN}.{to}"}],
        }


def webhook_statuses(*entries: dict) -> dict:
    """A `messages` webhook carrying delivery statuses, as Meta sends it."""
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": settings.meta_waba_id,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": settings.meta_phone_number_id,
                            },
                            "statuses": list(entries),
                        },
                    }
                ],
            }
        ],
    }


async def broadcast_flow(client, stub, template_id, contact_ids, fail) -> None:
    # A template still in review must not be sendable, whatever the form says.
    from modules.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='PENDING' WHERE id=:id"),
            {"id": template_id},
        )
    response = await client.post(
        "/broadcasts",
        json={"name": "Too early", "template_id": template_id, "audience": "all", "variables": VARIABLES},
    )
    if response.status_code != 409:
        fail(f"broadcasting a pending template should be 409, got {response.status_code}")
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='APPROVED' WHERE id=:id"),
            {"id": template_id},
        )

    # Missing values are caught before a single message is billed for.
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Half filled",
            "template_id": template_id,
            "audience": "all",
            "variables": {"body": {"1": "contact.name"}},
        },
    )
    if response.status_code != 422:
        fail(f"a missing variable should be 422, got {response.status_code}")
    elif "body {{2}}" not in json.dumps(response.json()):
        fail(f"the missing variable was not named: {response.json()}")

    # The form is driven by the API, so the API has to say what to collect.
    response = await client.get("/broadcasts/templates")
    listed = {t["name"]: t for t in response.json().get("templates", [])}
    if TEMPLATE_NAME not in listed:
        fail(f"the approved template is not offered for broadcast: {sorted(listed)}")
    else:
        required = listed[TEMPLATE_NAME]["variables"]
        if required["body"]["tokens"] != ["1", "2"]:
            fail(f"body tokens not reported: {required['body']['tokens']}")
        if [b["index"] for b in required["buttons"]] != [0]:
            fail(f"copy-code button not reported: {required['buttons']}")

    # The real send.
    stub.calls.clear()
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Weekend sale",
            "template_id": template_id,
            "audience": "all",
            "variables": VARIABLES,
        },
    )
    if response.status_code != 200:
        fail(f"create broadcast: {response.status_code} {response.text[:300]}")
        return
    broadcast_id = response.json()["broadcast"]["id"]

    if len(stub.calls) != 2:
        fail(f"expected 2 sends after deduplication, got {len(stub.calls)}")
    if {call["to"] for call in stub.calls} != {"919876543210", "919000000001"}:
        fail(f"wrong recipients: {[c['to'] for c in stub.calls]}")
    if not all(call["marketing"] for call in stub.calls):
        fail("a MARKETING template did not take the marketing edge")

    ada = next((c for c in stub.calls if c["to"] == "919876543210"), None)
    if ada is None or ada["components"] != [
        {
            "type": "body",
            "parameters": [
                {"type": "text", "text": "Ada Lovelace"},
                {"type": "text", "text": "50%"},
            ],
        },
        {
            "type": "button",
            "sub_type": "copy_code",
            "index": "0",
            "parameters": [{"type": "coupon_code", "coupon_code": "SAVE50"}],
        },
    ]:
        fail(f"per-recipient components are wrong: {ada}")

    response = await client.get(f"/broadcasts/{broadcast_id}")
    detail = response.json()
    if detail["broadcast"]["status"] != "COMPLETED":
        fail(f"broadcast did not complete: {detail['broadcast']['status']!r}")
    if detail["counts"].get("SENT") != 2:
        fail(f"counts after sending: {detail['counts']}")
    if detail["broadcast"]["total"] != 2:
        fail(f"total should be deduplicated, got {detail['broadcast']['total']}")

    # --- delivery statuses, the only thing that moves a row past SENT -------

    wamid = f"wamid.{RUN}.919876543210"
    other = f"wamid.{RUN}.919000000001"

    response = await client.post(
        "/webhooks/whatsapp",
        json=webhook_statuses(
            {"id": wamid, "status": "delivered", "timestamp": "1", "recipient_id": "919876543210"}
        ),
    )
    if response.status_code != 200:
        fail(f"delivery webhook: {response.status_code} {response.text[:200]}")

    # Meta delivers at least once and out of order: a late `sent` must not
    # walk a delivered recipient backwards.
    await client.post(
        "/webhooks/whatsapp",
        json=webhook_statuses(
            {"id": wamid, "status": "sent", "timestamp": "0", "recipient_id": "919876543210"}
        ),
    )

    await client.post(
        "/webhooks/whatsapp",
        json=webhook_statuses(
            {
                "id": other,
                "status": "failed",
                "timestamp": "2",
                "recipient_id": "919000000001",
                # Meta's per-user marketing frequency cap. Not our bug, and the
                # UI has to be able to say so.
                "errors": [
                    {
                        "code": 131049,
                        "title": "Message not delivered to maintain healthy ecosystem engagement.",
                        "error_data": {"details": "This message was not delivered."},
                    }
                ],
            }
        ),
    )

    response = await client.get(f"/broadcasts/{broadcast_id}")
    detail = response.json()
    by_phone = {r["phone"]: r for r in detail["recipients"]}

    if by_phone["919876543210"]["status"] != "DELIVERED":
        fail(f"a late `sent` regressed the row: {by_phone['919876543210']['status']!r}")
    if by_phone["919000000001"]["status"] != "FAILED":
        fail(f"a failed status did not land: {by_phone['919000000001']['status']!r}")
    if by_phone["919000000001"]["error_code"] != 131049:
        fail(f"the frequency-cap code was lost: {by_phone['919000000001']['error_code']!r}")
    if detail["counts"] != {"DELIVERED": 1, "FAILED": 1}:
        fail(f"counts after the webhooks: {detail['counts']}")

    # A status for a message that is not ours matches nothing, and is not an
    # error — replies and one-off sends arrive on this endpoint too.
    response = await client.post(
        "/webhooks/whatsapp",
        json=webhook_statuses(
            {"id": "wamid.someone-else", "status": "read", "timestamp": "3", "recipient_id": "1"}
        ),
    )
    if response.status_code != 200 or response.json()["applied"]:
        fail(f"an unrelated status should be a no-op: {response.text[:200]}")

    # --- a recipient Meta refuses fails alone ------------------------------

    stub.calls.clear()
    stub.fail_for = {"919000000001"}
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Partial failure",
            "template_id": template_id,
            "audience": "selected",
            "contact_ids": contact_ids,
            "variables": VARIABLES,
        },
    )
    stub.fail_for = set()
    partial_id = response.json()["broadcast"]["id"]

    detail = (await client.get(f"/broadcasts/{partial_id}")).json()
    if detail["counts"] != {"SENT": 1, "FAILED": 1}:
        fail(f"one refused recipient should not take down the rest: {detail['counts']}")
    if detail["broadcast"]["status"] != "COMPLETED":
        fail(f"a per-recipient refusal should not fail the broadcast: {detail['broadcast']}")
    refused = next(r for r in detail["recipients"] if r["phone"] == "919000000001")
    if refused["error_code"] != 131026:
        fail(f"the Graph error was not recorded: {refused}")

    # Two fan-outs racing over one broadcast must not both send. The
    # controller's status check cannot stop this — background tasks start
    # after the response is flushed — so the claim inside run_broadcast is
    # what has to hold.
    from modules.broadcasts.sender import run_broadcast

    stub.calls.clear()
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Double click",
            "template_id": template_id,
            "audience": "all",
            "variables": VARIABLES,
        },
    )
    raced_id = response.json()["broadcast"]["id"]
    sends_from_create = len(stub.calls)

    async with engine.begin() as conn:
        await conn.execute(
            sql_text(
                "UPDATE broadcast_recipients SET status='PENDING', message_id=NULL "
                "WHERE broadcast_id = :id"
            ),
            {"id": raced_id},
        )
        await conn.execute(
            sql_text("UPDATE broadcasts SET status='QUEUED' WHERE id=:id"),
            {"id": raced_id},
        )

    stub.calls.clear()
    await asyncio.gather(run_broadcast(raced_id), run_broadcast(raced_id))
    if len(stub.calls) != sends_from_create:
        fail(
            f"two concurrent fan-outs sent {len(stub.calls)} messages, "
            f"expected {sends_from_create}"
        )

    # --- a crash mid-chunk must not become a duplicate send ----------------
    #
    # The claim is what closes this: rows handed to Meta but never written back
    # are IN_FLIGHT, not PENDING, so Resume cannot re-send them by accident.
    stub.calls.clear()
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Interrupted",
            "template_id": template_id,
            "audience": "all",
            "variables": VARIABLES,
        },
    )
    crashed_id = response.json()["broadcast"]["id"]

    # Exactly the state a process death mid-chunk leaves behind.
    async with engine.begin() as conn:
        await conn.execute(
            sql_text(
                "UPDATE broadcast_recipients SET status='IN_FLIGHT', message_id=NULL "
                "WHERE broadcast_id = :id"
            ),
            {"id": crashed_id},
        )
        await conn.execute(
            sql_text("UPDATE broadcasts SET status='FAILED' WHERE id=:id"),
            {"id": crashed_id},
        )

    stub.calls.clear()
    response = await client.post(f"/broadcasts/{crashed_id}/retry")
    if response.json().get("queued") != 0:
        fail(f"Resume must not pick up unknown rows: {response.text[:200]}")
    if stub.calls:
        fail(f"Resume re-sent {len(stub.calls)} messages Meta may already have")

    detail = (await client.get(f"/broadcasts/{crashed_id}")).json()
    if detail["counts"].get("IN_FLIGHT") != 2:
        fail(f"unknown rows were not preserved: {detail['counts']}")

    # Opting in explicitly does re-send them.
    response = await client.post(
        f"/broadcasts/{crashed_id}/retry?include_unknown=true"
    )
    if response.json().get("released") != 2:
        fail(f"include_unknown did not release the rows: {response.text[:200]}")
    if len(stub.calls) != 2:
        fail(f"include_unknown sent {len(stub.calls)} messages, expected 2")

    # --- a rate limit must stay resumable, not become terminal -------------
    stub.calls.clear()
    stub.rate_limit_for = {"919000000001"}
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Throttled",
            "template_id": template_id,
            "audience": "all",
            "variables": VARIABLES,
        },
    )
    stub.rate_limit_for = set()
    limited_id = response.json()["broadcast"]["id"]

    detail = (await client.get(f"/broadcasts/{limited_id}")).json()
    if detail["counts"] != {"SENT": 1, "PENDING": 1}:
        fail(f"a rate-limited recipient should stay PENDING: {detail['counts']}")
    if detail["broadcast"]["status"] != "FAILED":
        fail(f"a throttled fan-out should stop early: {detail['broadcast']['status']!r}")

    # And Resume actually finishes it once the limit has passed.
    stub.calls.clear()
    response = await client.post(f"/broadcasts/{limited_id}/retry")
    if response.json().get("queued") != 1:
        fail(f"Resume after a rate limit: {response.text[:200]}")
    detail = (await client.get(f"/broadcasts/{limited_id}")).json()
    if detail["counts"] != {"SENT": 2}:
        fail(f"Resume did not finish the throttled broadcast: {detail['counts']}")

    # Nothing is pending, so a retry is a no-op rather than a second charge.
    response = await client.post(f"/broadcasts/{partial_id}/retry")
    if response.status_code != 200 or response.json()["queued"] != 0:
        fail(f"retry with nothing pending: {response.text[:200]}")

    # Sending is refused outright without a phone number to send from.
    phone_number_id, settings.meta_phone_number_id = settings.meta_phone_number_id, ""
    try:
        response = await client.post(
            "/broadcasts",
            json={"name": "No sender", "template_id": template_id, "audience": "all", "variables": VARIABLES},
        )
        if response.status_code != 503:
            fail(f"sending without a phone number id should be 503, got {response.status_code}")
    finally:
        settings.meta_phone_number_id = phone_number_id


async def seed() -> tuple[int, int, list[int]]:
    from modules.db import engine

    async with AsyncSession(engine) as session:
        role = await get_or_create_admin_role(session)
        assert role.id is not None
        user = User(**USER, password=hash_password(PASSWORD), role_id=role.id)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        assert user.id is not None
        # Captured now: the commit below expires every attribute, and reading
        # user.id after it triggers a lazy load outside the async context.
        user_id = user.id

        contacts = [
            Contact(
                name=name,
                phone={"country_code": country, "number": number},
                owner_id=user_id,
            )
            for name, country, number in CONTACTS
        ]
        template = Template(
            owner_id=user_id,
            channel="whatsapp",
            name=TEMPLATE_NAME,
            category="MARKETING",
            language="en_US",
            components=STORED_COMPONENTS,
            status="APPROVED",
            meta_template_id=f"meta-{RUN}",
            waba_id=settings.meta_waba_id,
        )
        session.add_all([*contacts, template])
        await session.commit()
        for row in (*contacts, template):
            await session.refresh(row)

        return user_id, template.id, [c.id for c in contacts]


async def cleanup(user_id: int) -> None:
    from modules.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text(
                "DELETE FROM broadcast_recipients WHERE broadcast_id IN "
                "(SELECT id FROM broadcasts WHERE owner_id = :id)"
            ),
            {"id": user_id},
        )
        await conn.execute(sql_text("DELETE FROM broadcasts WHERE owner_id = :id"), {"id": user_id})
        await conn.execute(sql_text("DELETE FROM contacts WHERE owner_id = :id"), {"id": user_id})
        await conn.execute(sql_text("DELETE FROM templates WHERE owner_id = :id"), {"id": user_id})
        await conn.execute(sql_text("DELETE FROM users WHERE id = :id"), {"id": user_id})


async def run() -> int:
    # Set before main is imported, so _active_waba_id() and the seeded rows
    # agree on which WABA this run belongs to.
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_use_mm_lite = True

    import main
    from modules.db import init_db

    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0

    failures: list[str] = []
    fail = failures.append
    user_id, template_id, contact_ids = await seed()

    stub = SendStub()
    original_send = whatsapp.send_template_message
    whatsapp.send_template_message = stub.send

    try:
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://tests") as client:
            response = await client.post(
                "/auth/login", json={"email": USER["email"], "password": PASSWORD}
            )
            if response.status_code != 200:
                fail(f"login: {response.status_code} {response.text[:200]}")
            else:
                await broadcast_flow(client, stub, template_id, contact_ids, fail)
    finally:
        whatsapp.send_template_message = original_send
        await cleanup(user_id)

    for line in failures:
        print("FAIL", line)
    print(f"broadcasts: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

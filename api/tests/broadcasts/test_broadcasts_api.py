"""End-to-end check of the broadcast routes, against a real Postgres.

Covers the things the payload unit checks cannot: that a broadcast fans out to
one Graph call per recipient, that duplicate numbers are charged for once,
that marketing templates take the Marketing Messages edge, and that a delivery
status webhook lands on the right recipient and only ever moves them forward.

    docker compose up -d db
    .venv/bin/python -m tests.broadcasts.test_broadcasts_api

Skips with exit 0 only if the database is unreachable. Rows it creates are
removed at the end.
"""

import asyncio
import csv
import hashlib
import io
import hmac
import json
import secrets
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from sqlalchemy import text as sql_text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_password
from app.models.contacts import Contact
from app.core.settings import settings
from app.models.templates import Template, utcnow
from app.models.users import User
from app.core import whatsapp_client as whatsapp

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

# Two people. A number can't be stored twice (test_contacts_shared.py).
CONTACTS = [
    ("Ada Lovelace", "91", "9876543210"),
    ("Grace Hopper", "91", "9000000001"),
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


# Meta's answer for a STANDARD number with no daily limit.
UNLIMITED = {"throughput": "STANDARD", "is_on_biz_app": False, "messaging_limit": "TIER_UNLIMITED"}

# wamid -> the callback data its send carried. webhook_statuses() adds it to a
# status for that wamid, as Meta does.
CALLBACKS: dict[str, str] = {}
# The seeded contacts' ids, for create().
SEEDED: list[int] = []


class SendStub:
    """Stands in for the Graph send edge, and records every call."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_for: set[str] = set()
        self.rate_limit_for: set[str] = set()
        self.unknown_for: set[str] = set()
        # phone -> the Meta error code its send is refused with.
        self.refuse_with: dict[str, int] = {}
        # Awaited once, on the next send — to act "while the send is running".
        self.during_send = None

    async def send(self, *, to, name, language, components=None, marketing=False, phone_number_id=None, client=None,
                   timeout=None, callback_data=None):
        if self.during_send is not None:
            hook, self.during_send = self.during_send, None
            await hook()
        message_id = f"wamid.{RUN}.{uuid4().hex}"
        if callback_data:
            CALLBACKS[message_id] = callback_data
        self.calls.append(
            {
                "to": to,
                "name": name,
                "language": language,
                "components": components,
                "marketing": marketing,
                "message_id": message_id,
                "callback_data": callback_data,
            }
        )
        if to in self.rate_limit_for:
            raise whatsapp.MetaApiError(
                429, {"error": {"code": 130429, "message": "Rate limit hit"}}
            )
        if to in self.unknown_for:
            raise whatsapp.MetaApiError(
                502, {"error": {"message": "Response lost after sending"}}
            )
        if to in self.refuse_with:
            raise whatsapp.MetaApiError(
                400, {"error": {"code": self.refuse_with[to], "message": "Refused"}}
            )
        if to in self.fail_for:
            raise whatsapp.MetaApiError(
                400,
                {"error": {"code": 131026, "message": "Receiver is not a WhatsApp user"}},
            )
        return {
            "messaging_product": "whatsapp",
            "contacts": [{"input": to, "wa_id": to}],
            "messages": [{"id": message_id}],
        }


def webhook_statuses(*entries: dict) -> dict:
    """A `messages` webhook carrying delivery statuses, as Meta sends it: with
    the callback data the message was sent with, if it was ours."""
    entries = tuple(
        {"biz_opaque_callback_data": CALLBACKS[e["id"]], **e} if e.get("id") in CALLBACKS else e
        for e in entries
    )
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


def webhook_reply(phone: str, text: str) -> dict:
    """An inbound customer message, as Meta sends it."""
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
                            "metadata": {"phone_number_id": settings.meta_phone_number_id},
                            "messages": [
                                {
                                    "from": phone,
                                    "id": f"wamid.in.{uuid4().hex}",
                                    "timestamp": str(int(datetime.now(timezone.utc).timestamp())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def webhook_preference(phone: str, value: str, timestamp: int) -> dict:
    """A person stopping or resuming marketing messages in WhatsApp, as Meta sends it."""
    return {"object": "whatsapp_business_account", "entry": [{"id": settings.meta_waba_id, "changes": [
        {"field": "user_preferences", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": settings.meta_phone_number_id},
            "user_preferences": [{"wa_id": phone, "category": "marketing_messages", "value": value,
                                  "timestamp": timestamp}]}}]}]}


def webhook_failed(phone: str, code: int, timestamp: int) -> dict:
    """A failed status for a message sent to phone."""
    return {"object": "whatsapp_business_account", "entry": [{"id": settings.meta_waba_id, "changes": [
        {"field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": settings.meta_phone_number_id},
            "statuses": [{"id": f"wamid.out.{uuid4().hex}", "status": "failed", "timestamp": str(timestamp),
                          "recipient_id": phone, "errors": [{"code": code, "title": "failed"}]}]}}]}]}


async def post_webhook(client, payload: dict):
    """Sign the exact body sent, as Meta does in a configured environment."""
    raw = json.dumps(payload).encode()
    signature = hmac.new(settings.meta_app_secret.encode(), raw, hashlib.sha256).hexdigest()
    response = await client.post(
        "/webhooks/whatsapp",
        content=raw,
        headers={"content-type": "application/json", "x-hub-signature-256": f"sha256={signature}"},
    )
    await drain_webhooks()
    return response


PENDING_WEBHOOKS = []


def queue_envelope(raw: bytes) -> dict:
    """What the API puts on the webhook queue for a signed body."""
    import base64
    return {"id": str(uuid4()), "body": base64.b64encode(raw).decode(), "digest": hashlib.sha256(raw).hexdigest(),
        "received_at": datetime.now(timezone.utc).isoformat(), "app_ref": "tests", "waba": settings.meta_waba_id,
        "number": settings.meta_phone_number_id}


async def queue_webhook(raw, **kwargs):
    envelope = queue_envelope(raw)
    PENDING_WEBHOOKS.append(envelope)
    return envelope["id"]


async def drain_webhooks():
    from app.workers.webhook_worker import process
    while PENDING_WEBHOOKS:
        envelope = PENDING_WEBHOOKS.pop(0)
        try:
            await process(envelope)
        except Exception:
            PENDING_WEBHOOKS.insert(0, envelope)
            raise


def skip_rabbitmq() -> None:
    """Creates start no workflow; drain() runs due broadcasts in-process instead.
    The workflow itself is covered by test_broadcast_workflow.py and test_broadcast_worker.py."""
    from app.services import broadcasts as broadcast_service
    from app.core import whatsapp_connection as connection
    # Fixtures intentionally replace credentials; never reload a developer's .env.
    connection._configured.meta_credentials_source = "database"
    from app.workers import webhook_worker as worker
    worker.publish = queue_webhook

    # Create starts nothing; Resume reports the workflow woken.
    broadcast_service.start_broadcast = AsyncMock(side_effect=lambda broadcast_id, resume=False: resume)
    broadcast_service.signal_broadcast = AsyncMock(return_value=False)
    # No real Meta to ask for the number's limits: the documented default
    # speed and no daily limit (test_broadcast_pacing.py covers both).
    whatsapp.get_sending_limits = AsyncMock(return_value=UNLIMITED)
    from app.workers import upload_importer as importer

    # No import worker: each queued batch is saved at once, in-process.
    # test_uploads.py covers the real queue.
    importer.publish = AsyncMock(side_effect=importer.handle)


def csv_bytes(sheet: list[list[str]]) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows(sheet)
    return out.getvalue().encode()


async def post_file(client, name: str, content: bytes, mapping=None):
    """What the contacts page does: the file itself as the request body."""
    params = {"file_name": name} | ({"mapping": json.dumps(mapping)} if mapping else {})
    return await client.post("/contacts/uploads", params=params, content=content)


async def send_sheet(client, name: str, sheet: list[list[str]], mapping=None) -> dict:
    """Upload a sheet as a CSV file; the upload as it stands once every row is queued."""
    response = await post_file(client, name, csv_bytes(sheet), mapping)
    assert response.status_code == 200, response.text
    return (await client.get(f"/contacts/uploads/{response.json()['upload']['id']}")).json()["upload"]


async def use_clickhouse(database: str) -> None:
    """Counts and delivery statuses live in ClickHouse: give the suite its own
    database there, emptied first. drop_clickhouse() removes it."""
    from app.core import clickhouse

    clickhouse.DATABASE = "default"
    await clickhouse.execute(f"DROP DATABASE IF EXISTS {database}")
    await clickhouse.execute(f"CREATE DATABASE {database}")
    clickhouse.DATABASE = database
    assert await clickhouse.init_clickhouse()


async def drop_clickhouse(database: str) -> None:
    from app.core import clickhouse

    clickhouse.DATABASE = "default"
    await clickhouse.execute(f"DROP DATABASE IF EXISTS {database}")


async def run_once(broadcast_id: int) -> None:
    """BroadcastWorkflow's steps for one broadcast, up to where the workflow would wait (a
    backoff, a pause) or finish. An error fails it, as the workflow does once retries run out."""
    from app.workers import broadcast_sender as sender
    from app.temporal.workflows.broadcast_workflow import (
        ACCOUNT_REASON,
        ALLOWANCE_RECHECK,
        FAILED_REASON,
        OVER_LIMIT_REASON,
        THROTTLE_BACKOFF,
    )

    try:
        if problem := await sender.prepare(broadcast_id):
            return await sender.save_status(broadcast_id, "FAILED", problem)
        decision, budget = await sender.check_allowance(broadcast_id)
        if decision == "over":
            return await sender.save_status(broadcast_id, "PAUSED", OVER_LIMIT_REASON)
        if decision == "wait":
            return await sender.save_status(broadcast_id, "WAITING", wait=ALLOWANCE_RECHECK)
        await sender.save_status(broadcast_id, "SENDING")
        while True:
            outcome, counted, *reason = await sender.send_chunk(broadcast_id, budget)
            if budget is not None:
                budget -= counted
            if outcome == "done":
                return await sender.complete(broadcast_id)
            if outcome == "account":
                return await sender.save_status(broadcast_id, "PAUSED", *(reason or [ACCOUNT_REASON]))
            if outcome == "paused":
                return await sender.save_status(broadcast_id, "PAUSED")
            if outcome == "cancelled":
                return await sender.save_status(broadcast_id, "CANCELLED")
            if outcome == "throttled":
                return await sender.save_status(broadcast_id, "WAITING", wait=THROTTLE_BACKOFF)
            if outcome == "busy":
                await asyncio.sleep(0.05)
    except Exception:
        await sender.save_status(broadcast_id, "FAILED", FAILED_REASON)
        raise


async def drain() -> None:
    """Run every due broadcast to its end, or to where its workflow would wait."""
    from sqlmodel import or_, select

    from app.models.broadcasts import Broadcast
    from app.core.db import engine
    from app.models.templates import utcnow

    while True:
        async with AsyncSession(engine) as session:
            broadcast_id = (
                await session.exec(
                    select(Broadcast.id)
                    .where(or_(Broadcast.status == "SENDING",
                               Broadcast.status.in_(("QUEUED", "WAITING")) & (Broadcast.run_after <= utcnow())))
                    .order_by(Broadcast.run_after)
                    .limit(1)
                )
            ).first()
        if broadcast_id is None:
            return
        try:
            await run_once(broadcast_id)
        except Exception as error:
            print(f"broadcast {broadcast_id} failed: {error!r}")


async def broadcast_flow(client, stub, template_id, contact_ids, fail) -> None:
    # A template still in review must not be sendable, whatever the form says.
    from app.core.db import engine

    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='PENDING' WHERE id=:id"),
            {"id": template_id},
        )
    response = await client.post(
        "/broadcasts",
        json={"name": "Too early", "template_id": template_id, "contact_ids": SEEDED, "variables": VARIABLES},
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
            "contact_ids": SEEDED,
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

    stub.calls.clear()
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Weekend sale",
            "template_id": template_id,
            "contact_ids": SEEDED,
            "variables": VARIABLES,
        },
    )
    if response.status_code != 200:
        fail(f"create broadcast: {response.status_code} {response.text[:300]}")
        return
    broadcast_id = response.json()["broadcast"]["id"]

    # The request itself sends nothing; the worker does.
    if stub.calls:
        fail(f"create sent {len(stub.calls)} messages inline; the worker should")
    await drain()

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
    if detail["delivery_outcome"] != "AWAITING_DELIVERY":
        fail(f"Graph acceptance was misreported as delivery: {detail['delivery_outcome']}")
    if detail["broadcast"]["total"] != 2:
        fail(f"total should be deduplicated, got {detail['broadcast']['total']}")

    # --- delivery statuses, the only thing that moves a row past SENT -------

    wamid = next(c["message_id"] for c in stub.calls if c["to"] == "919876543210")
    other = next(c["message_id"] for c in stub.calls if c["to"] == "919000000001")

    response = await post_webhook(
        client,
        webhook_statuses(
            {"id": wamid, "status": "delivered", "timestamp": "1", "recipient_id": "919876543210"}
        ),
    )
    if response.status_code != 200:
        fail(f"delivery webhook: {response.status_code} {response.text[:200]}")

    # Meta delivers at least once and out of order: a late `sent` must not
    # walk a delivered recipient backwards.
    await post_webhook(
        client,
        webhook_statuses(
            {"id": wamid, "status": "sent", "timestamp": "0", "recipient_id": "919876543210"}
        ),
    )

    await post_webhook(
        client,
        webhook_statuses(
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
    response = await post_webhook(
        client,
        webhook_statuses(
            {"id": "wamid.someone-else", "status": "read", "timestamp": "3", "recipient_id": "1"}
        ),
    )
    if response.status_code != 200:
        fail(f"an unrelated status should be a no-op: {response.text[:200]}")

    # --- a recipient Meta refuses fails alone ------------------------------

    stub.calls.clear()
    stub.fail_for = {"919000000001"}
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Partial failure",
            "template_id": template_id,
            
            "contact_ids": contact_ids,
            "variables": VARIABLES,
        },
    )
    partial_id = response.json()["broadcast"]["id"]
    await drain()
    stub.fail_for = set()

    detail = (await client.get(f"/broadcasts/{partial_id}")).json()
    if detail["counts"] != {"SENT": 1, "FAILED": 1}:
        fail(f"one refused recipient should not take down the rest: {detail['counts']}")
    if detail["delivery_outcome"] != "PARTIAL_FAILURE":
        fail(f"partial failure was not reported: {detail['delivery_outcome']}")
    if detail["broadcast"]["status"] != "COMPLETED":
        fail(f"a per-recipient refusal should not fail the broadcast: {detail['broadcast']}")
    refused = next(r for r in detail["recipients"] if r["phone"] == "919000000001")
    if refused["error_code"] != 131026:
        fail(f"the Graph error was not recorded: {refused}")

    stub.calls.clear()
    stub.fail_for = {"919876543210"}
    response = await client.post(
        "/broadcasts",
        json={"name": "All refused", "template_id": template_id,
              "contact_ids": [contact_ids[0]],
              "variables": VARIABLES},
    )
    refused_id = response.json()["broadcast"]["id"]
    await drain()
    stub.fail_for.clear()
    detail = (await client.get(f"/broadcasts/{refused_id}")).json()
    if detail["delivery_outcome"] != "FAILED":
        fail(f"all-refused broadcast was reported as success: {detail['delivery_outcome']}")

    # --- a template-wide refusal pauses instead of failing everyone ---------

    stub.calls.clear()
    stub.refuse_with = {"919876543210": 132000, "919000000001": 132000}
    systemic_id = (await create(client, template_id=template_id))["broadcast"]["id"]
    await drain()
    stub.refuse_with = {}
    detail = (await client.get(f"/broadcasts/{systemic_id}")).json()
    if detail["broadcast"]["status"] != "PAUSED" or "FAILED" in detail["counts"]:
        fail(f"a 132000 should pause, not fail contacts: {detail['broadcast']} {detail['counts']}")
    if "Sync templates" not in (detail["broadcast"]["status_reason"] or ""):
        fail(f"the pause should name a fix the operator can make: {detail['broadcast']['status_reason']!r}")
    # Meta accepting again stands in for the template sync the reason asks for.
    response = await client.post(f"/broadcasts/{systemic_id}/retry")
    if response.json().get("queued") != 2:
        fail(f"Resume should retry both unsent contacts: {response.text[:200]}")
    await drain()
    detail = (await client.get(f"/broadcasts/{systemic_id}")).json()
    if detail["broadcast"]["status"] != "COMPLETED" or detail["counts"] != {"SENT": 2}:
        fail(f"after Resume everyone should be sent: {detail['broadcast']} {detail['counts']}")

    # 132012 (parameter format) can come from one contact's data, so it stays per-contact.
    stub.refuse_with = {"919000000001": 132012}
    format_id = (await create(client, template_id=template_id))["broadcast"]["id"]
    await drain()
    stub.refuse_with = {}
    detail = (await client.get(f"/broadcasts/{format_id}")).json()
    if detail["broadcast"]["status"] != "COMPLETED" or detail["counts"] != {"SENT": 1, "FAILED": 1}:
        fail(f"a 132012 should fail only that contact: {detail['broadcast']} {detail['counts']}")

    # A queued campaign must not silently switch to a different sender WABA
    # after onboarding credentials are changed.
    stub.calls.clear()
    response = await client.post(
        "/broadcasts",
        json={"name": "Different WABA", "template_id": template_id,
              "contact_ids": [contact_ids[0]],
              "variables": VARIABLES},
    )
    changed_id = response.json()["broadcast"]["id"]
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE broadcasts SET waba_id='another-waba' WHERE id=:id"),
            {"id": changed_id},
        )
    await drain()
    detail = (await client.get(f"/broadcasts/{changed_id}")).json()
    if stub.calls or detail["broadcast"]["status"] != "FAILED":
        fail("A campaign was sent through a different WABA")

    # Compare-and-set progress must prevent racing fan-outs (a retried step overlapping a hung
    # one); a request-time status check cannot serialize background tasks.

    stub.calls.clear()
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Double click",
            "template_id": template_id,
            "contact_ids": SEEDED,
            "variables": VARIABLES,
        },
    )
    raced_id = response.json()["broadcast"]["id"]
    await drain()
    sends_from_create = len(stub.calls)

    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE broadcasts SET status='QUEUED', taken_through=0 WHERE id=:id"),
            {"id": raced_id},
        )

    stub.calls.clear()
    await asyncio.gather(run_once(raced_id), run_once(raced_id))
    if len(stub.calls) != sends_from_create:
        fail(
            f"two concurrent fan-outs sent {len(stub.calls)} messages, "
            f"expected {sends_from_create}"
        )

    # Recover unrecorded in-flight contacts as UNKNOWN after a crash; never resend automatically.
    stub.calls.clear()
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    crashed = await create(client, template_id=template_id, scheduled_at=later)
    crashed_id = crashed["broadcast"]["id"]
    # Exactly the state a process death mid-chunk leaves behind: both taken,
    # nothing recorded.
    async with engine.begin() as conn:
        await conn.execute(
            sql_text(
                "UPDATE broadcasts SET status='FAILED', taken_through=:last, in_flight=CAST(:ids AS jsonb) WHERE id=:id"
            ),
            {"id": crashed_id, "last": max(contact_ids), "ids": json.dumps(sorted(contact_ids))},
        )

    response = await client.post(f"/broadcasts/{crashed_id}/retry")
    if response.status_code != 200 or response.json().get("queued") != 0:
        fail(f"Resume must not count unknown contacts as pending: {response.text[:200]}")
    await drain()
    if stub.calls:
        fail(f"Resume re-sent {len(stub.calls)} messages Meta may already have")
    detail = (await client.get(f"/broadcasts/{crashed_id}")).json()
    if detail["counts"] != {"IN_FLIGHT": 2} or detail["broadcast"]["status"] != "COMPLETED":
        fail(f"the interrupted chunk should be UNKNOWN: {detail['counts']} {detail['broadcast']['status']}")

    # One had reached Meta after all: its webhook settles it.
    await post_webhook(client, webhook_statuses({
        "id": "wamid.crashed", "status": "sent", "timestamp": "5", "recipient_id": "919876543210",
        "biz_opaque_callback_data": f"{crashed_id}:{min(contact_ids)}",
    }))
    detail = (await client.get(f"/broadcasts/{crashed_id}")).json()
    if detail["counts"] != {"SENT": 1, "IN_FLIGHT": 1}:
        fail(f"a webhook should settle an UNKNOWN contact: {detail['counts']}")

    # Opting in explicitly re-sends only the one still unknown.
    response = await client.post(f"/broadcasts/{crashed_id}/retry?include_unknown=true")
    if response.json().get("released") != 1:
        fail(f"include_unknown should release the one unknown contact: {response.text[:200]}")
    await drain()
    if [c["to"] for c in stub.calls] != ["919000000001"]:
        fail(f"include_unknown sent {[c['to'] for c in stub.calls]}, expected only Grace")

    # --- a rate limit must stay resumable, not become terminal -------------
    stub.calls.clear()
    stub.rate_limit_for = {"919000000001"}
    response = await client.post(
        "/broadcasts",
        json={
            "name": "Throttled",
            "template_id": template_id,
            "contact_ids": SEEDED,
            "variables": VARIABLES,
        },
    )
    limited_id = response.json()["broadcast"]["id"]
    await drain()
    stub.rate_limit_for = set()

    detail = (await client.get(f"/broadcasts/{limited_id}")).json()
    if detail["counts"] != {"SENT": 1, "PENDING": 1}:
        fail(f"a rate-limited recipient should stay PENDING: {detail['counts']}")
    page = (await client.get(f"/broadcasts/{limited_id}", params={"status": "PENDING"})).json()
    if page["recipients_total"] != 1 or [r["status"] for r in page["recipients"]] != ["PENDING"]:
        fail(f"the PENDING filter should list who hasn't been sent to: {page['recipients']}")
    page = (await client.get(f"/broadcasts/{limited_id}", params={"status": "PENDING", "q": page["recipients"][0]["phone"]})).json()
    if page["recipients_total"] != 1:
        fail(f"search should find a PENDING recipient: {page['recipients']}")
    # Waiting to retry by itself, not failed: the status has to say so.
    if detail["broadcast"]["status"] != "WAITING":
        fail(f"a throttled fan-out should back off as WAITING: {detail['broadcast']['status']!r}")
    run_after = datetime.fromisoformat(detail["broadcast"]["run_after"])
    if run_after <= datetime.now(timezone.utc):
        fail(f"a throttled broadcast should retry later, run_after={run_after}")

    # And Resume actually finishes it once the limit has passed.
    stub.calls.clear()
    response = await client.post(f"/broadcasts/{limited_id}/retry")
    if response.json().get("queued") != 1:
        fail(f"Resume after a rate limit: {response.text[:200]}")
    await drain()
    detail = (await client.get(f"/broadcasts/{limited_id}")).json()
    if detail["counts"] != {"SENT": 2}:
        fail(f"Resume did not finish the throttled broadcast: {detail['counts']}")

    # A lost response may mean Meta accepted the POST. Resume must leave that
    # recipient alone, even though there is no wamid to reconcile it with.
    stub.calls.clear()
    stub.unknown_for = {"919000000001"}
    response = await client.post(
        "/broadcasts",
        json={"name": "Unknown outcome", "template_id": template_id,
              "contact_ids": SEEDED, "variables": VARIABLES},
    )
    unknown_id = response.json()["broadcast"]["id"]
    await drain()
    stub.unknown_for.clear()
    detail = (await client.get(f"/broadcasts/{unknown_id}")).json()
    if detail["counts"] != {"SENT": 1, "IN_FLIGHT": 1}:
        fail(f"a lost response must remain unknown: {detail['counts']}")
    calls_before_retry = len(stub.calls)
    response = await client.post(f"/broadcasts/{unknown_id}/retry")
    await drain()
    if response.json().get("queued") != 0 or len(stub.calls) != calls_before_retry:
        fail("Resume repeated a send whose outcome was unknown")

    # Nothing is pending, so a retry is a no-op rather than a second charge.
    response = await client.post(f"/broadcasts/{partial_id}/retry")
    if response.status_code != 200 or response.json()["queued"] != 0:
        fail(f"retry with nothing pending: {response.text[:200]}")

    await upload_flow(client, stub, template_id, fail)
    await lifecycle_flow(client, stub, template_id, contact_ids, fail)
    await opt_out_flow(client, stub, template_id, contact_ids, fail)
    await inbox_thread_flow(client, stub, template_id, fail)

    # Sending is refused outright without a phone number to send from.
    phone_number_id, settings.meta_phone_number_id = settings.meta_phone_number_id, ""
    try:
        response = await client.post(
            "/broadcasts",
            json={"name": "No sender", "template_id": template_id, "contact_ids": SEEDED, "variables": VARIABLES},
        )
        if response.status_code != 503:
            fail(f"sending without a phone number id should be 503, got {response.status_code}")
    finally:
        settings.meta_phone_number_id = phone_number_id


async def upload_flow(client, stub, template_id, fail) -> None:
    """Send to an upload: values come from the file's own row."""
    sheet = [["Name", "Phone", "Coupon"], ["Ada From File", "+919876543210", "ADA20"], ["Grace", "+919000000001", "GR30"]]
    from app.workers import upload_importer as importer

    held = []
    with patch.object(importer, "publish", AsyncMock(side_effect=held.append)):
        upload = await send_sheet(client, "sale.csv", sheet)
    if upload["columns"] != ["name", "coupon"]:
        fail(f"upload columns: {upload['columns']}")

    body = {"name": "From a file", "template_id": template_id, "upload_id": upload["id"],
            "variables": {**VARIABLES, "body": {"1": "contact.name", "2": "contact.coupon"}}}
    response = await client.post("/broadcasts", json=body)
    if response.status_code != 409:
        fail(f"an upload still importing should be refused with 409: {response.status_code}")
    for job in held:
        await importer.handle(job)

    response = await client.post("/broadcasts", json={**body, "variables": {
        **VARIABLES, "body": {"1": "contact.name", "2": "contact.nope"}}})
    if response.status_code != 422 or "contact.nope" not in response.text:
        fail(f"a column the file doesn't have should be 422: {response.status_code} {response.text[:200]}")

    stub.calls.clear()
    response = await client.post("/broadcasts", json=body)
    if response.status_code != 200 or response.json()["broadcast"]["total"] != 2:
        fail(f"broadcast to an upload: {response.status_code} {response.text[:200]}")
        return
    await drain()
    sent = {c["to"]: [p["text"] for p in c["components"][0]["parameters"]] for c in stub.calls}
    if sent != {"919876543210": ["Ada From File", "ADA20"], "919000000001": ["Grace", "GR30"]}:
        fail(f"values should come from the file's rows: {sent}")
    detail = (await client.get(f"/broadcasts/{response.json()['broadcast']['id']}")).json()
    if {r["name"] for r in detail["recipients"]} != {"Ada From File", "Grace"} or detail["counts"] != {"SENT": 2}:
        fail(f"recipients should show the file's names: {detail['recipients']} {detail['counts']}")
    contact = (await client.get("/contacts", params={"q": "9876543210"})).json()["contacts"][0]
    if contact["name"] != "Ada Lovelace":
        fail(f"the contact itself must not change: {contact['name']}")

    # Two files at once: Grace is in both and is sent once, with the first file's values.
    more = [["Name", "Phone", "Coupon"], ["Grace Again", "+919000000001", "GR99"], ["Linus", "+919000000002", "LI10"]]
    held.clear()
    with patch.object(importer, "publish", AsyncMock(side_effect=held.append)):
        second_upload = await send_sheet(client, "more.csv", more)
    for job in held:
        await importer.handle(job)
    stub.calls.clear()
    merged = await client.post("/broadcasts", json={**body, "upload_id": None, "upload_ids": [upload["id"], second_upload["id"]]})
    if merged.status_code != 200 or merged.json()["broadcast"]["total"] != 3:
        fail(f"two files should merge to 3 people: {merged.status_code} {merged.text[:200]}")
    else:
        await drain()
        sent = {c["to"]: [p["text"] for p in c["components"][0]["parameters"]] for c in stub.calls}
        if sent != {"919876543210": ["Ada From File", "ADA20"], "919000000001": ["Grace", "GR30"],
                    "919000000002": ["Linus", "LI10"]}:
            fail(f"merged files should send each person once, first file winning: {sent}")
    both = await client.post("/broadcasts", json={**body, "upload_id": upload["id"], "upload_ids": [second_upload["id"]]})
    if both.status_code != 422:
        fail(f"a file and a list of files together should be 422: {both.status_code}")

    broadcast_id = response.json()["broadcast"]["id"]

    async def listed(**params) -> tuple[list[str], int]:
        page = await client.get(f"/broadcasts/{broadcast_id}", params=params)
        if page.status_code != 200:
            fail(f"recipients {params}: {page.status_code} {page.text[:200]}")
            return [], -1
        return [r["phone"] for r in page.json()["recipients"]], page.json()["recipients_total"]

    first, total = await listed(limit=1, offset=0)
    second, _ = await listed(limit=1, offset=1)
    if total != 2 or len(first) != 1 or len(second) != 1 or first == second:
        fail(f"recipients should page one at a time: {first} {second} of {total}")
    if await listed(q="+91 98765") != (["919876543210"], 1):
        fail("search by number should reach any recipient, whatever the formatting")
    if await listed(q="grace") != (["919000000001"], 1):
        fail("search by name should reach any recipient")
    if (await listed(q="%"))[1] != 0:
        fail("a % in a search is a character, not a wildcard")
    if (await listed(status="SENT"))[1] != 2 or (await listed(status="READ")) != ([], 0):
        fail("the status filter should come from the server")
    if len((await listed(status="SENT", limit=1))[0]) != 1:
        fail("a filtered list should page too")
    if (await listed(status="SENT", q="grace")) != (["919000000001"], 1) or (await listed(status="READ", q="grace"))[1] != 0:
        fail("search and status should combine")
    if await listed(status="PENDING") != ([], 0):
        fail("everyone was sent, so nobody is pending")
    if (await client.get(f"/broadcasts/{broadcast_id}", params={"status": "NOPE"})).status_code != 422:
        fail("an unknown status should be 422")


async def create(client, **overrides) -> dict:
    body = {"name": "Run", "template_id": None, "contact_ids": SEEDED, "variables": VARIABLES}
    body.update(overrides)
    return (await client.post("/broadcasts", json=body)).json()


async def lifecycle_flow(client, stub, template_id, contact_ids, fail) -> None:
    from app.core.db import engine

    # --- a dead worker's broadcast is picked up again ----------------------
    # Temporal retries the step on another worker; nothing in the row blocks it.
    stub.calls.clear()
    stale_id = (await create(client, template_id=template_id))["broadcast"]["id"]
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE broadcasts SET status='SENDING' WHERE id=:id"),
            {"id": stale_id},
        )
    await drain()
    detail = (await client.get(f"/broadcasts/{stale_id}")).json()
    if len(stub.calls) != 2 or detail["broadcast"]["status"] != "COMPLETED":
        fail(f"a stale SENDING broadcast was not reclaimed: {len(stub.calls)} sends, {detail['broadcast']['status']}")

    # --- Pause while sending wins over the sender's final write ------------
    stub.calls.clear()
    paused_id = (await create(client, template_id=template_id))["broadcast"]["id"]

    async def pause():
        response = await client.post(f"/broadcasts/{paused_id}/pause")
        if response.status_code != 200:
            fail(f"pause while sending: {response.status_code} {response.text[:200]}")

    # With a rate limit in the same chunk: the operator's pause must still win over the backoff.
    stub.during_send = pause
    stub.rate_limit_for = {"919000000001"}
    await drain()
    stub.rate_limit_for = set()
    detail = (await client.get(f"/broadcasts/{paused_id}")).json()
    if detail["broadcast"]["status"] != "PAUSED":
        fail(f"the end-of-run write clobbered PAUSED: {detail['broadcast']['status']!r}")
    # Accepted sends are done; the rate-limited one and any the pause stopped
    # before dispatch (send order varies) must all be resumed.
    accepted = sum(c["to"] not in {"919000000001"} for c in stub.calls)
    # Temporal unreachable: a paused workflow can't be woken, so Resume says so instead of a
    # success that never sends.
    from app.services import broadcasts as broadcast_service
    with patch.object(broadcast_service, "start_broadcast", AsyncMock(return_value=False)):
        response = await client.post(f"/broadcasts/{paused_id}/retry")
    if response.status_code != 503:
        fail(f"Resume with Temporal unreachable should be 503, got {response.status_code}")
    response = await client.post(f"/broadcasts/{paused_id}/retry")
    if accepted > 1 or response.json().get("queued") != 2 - accepted:
        fail(f"Resume after pause: {accepted} accepted, {response.text[:200]}")
    await drain()

    # --- scheduling ---------------------------------------------------------
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    response = await client.post(
        "/broadcasts",
        json={"name": "Past", "template_id": template_id, "contact_ids": SEEDED, "variables": VARIABLES,
              "scheduled_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()},
    )
    if response.status_code != 422:
        fail(f"a schedule in the past should be 422, got {response.status_code}")
    response = await client.post(
        "/broadcasts",
        json={"name": "Naive", "template_id": template_id, "contact_ids": SEEDED, "variables": VARIABLES,
              "scheduled_at": "2099-01-01T10:00:00"},
    )
    if response.status_code != 422:
        fail(f"a schedule without a timezone should be 422, got {response.status_code}")

    stub.calls.clear()
    scheduled = await create(client, template_id=template_id, scheduled_at=later)
    scheduled_id = scheduled["broadcast"]["id"]
    if not scheduled.get("message", "").startswith("Scheduled"):
        fail(f"scheduled create message: {scheduled.get('message')!r}")
    await drain()
    if stub.calls:
        fail("a scheduled broadcast was sent early")
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE broadcasts SET run_after=NOW() - INTERVAL '1 second' WHERE id=:id"),
            {"id": scheduled_id},
        )
    await drain()
    if len(stub.calls) != 2:
        fail(f"a due scheduled broadcast sent {len(stub.calls)}, expected 2")

    # --- the template is checked again when the send starts ----------------
    stub.calls.clear()
    lapsed_id = (await create(client, template_id=template_id, scheduled_at=later))["broadcast"]["id"]
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='PAUSED' WHERE id=:id"), {"id": template_id}
        )
        await conn.execute(
            sql_text("UPDATE broadcasts SET run_after=NOW() WHERE id=:id"), {"id": lapsed_id}
        )
    await drain()
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE templates SET status='APPROVED' WHERE id=:id"), {"id": template_id}
        )
    detail = (await client.get(f"/broadcasts/{lapsed_id}")).json()
    if stub.calls or detail["broadcast"]["status"] != "FAILED":
        fail(f"a template paused before the run still sent: {detail['broadcast']}")
    if detail["broadcast"]["status_reason"] != "The template is paused at Meta, so nothing was sent":
        fail(f"a FAILED broadcast doesn't say why: {detail['broadcast']['status_reason']!r}")

    # --- cancel is final ----------------------------------------------------
    stub.calls.clear()
    cancel_id = (await create(client, template_id=template_id, scheduled_at=later))["broadcast"]["id"]
    response = await client.post(f"/broadcasts/{cancel_id}/cancel")
    if response.status_code != 200:
        fail(f"cancel a scheduled broadcast: {response.status_code} {response.text[:200]}")
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE broadcasts SET run_after=NOW() WHERE id=:id"), {"id": cancel_id}
        )
    await drain()
    if stub.calls:
        fail("a cancelled broadcast was sent")
    for action in ("retry", "pause", "cancel"):
        response = await client.post(f"/broadcasts/{cancel_id}/{action}")
        if response.status_code != 409:
            fail(f"{action} on a cancelled broadcast should be 409, got {response.status_code}")

    # --- test send: one real call, nothing recorded ------------------------
    stub.calls.clear()
    before = (await client.get("/broadcasts")).json()["total"]
    response = await client.post(
        "/broadcasts/test",
        json={"template_id": template_id, "variables": VARIABLES, "contact_id": contact_ids[0]},
    )
    if response.status_code != 200 or len(stub.calls) != 1:
        fail(f"test send: {response.status_code} {response.text[:200]}, {len(stub.calls)} calls")
    elif stub.calls[0]["components"][0]["parameters"][0]["text"] != "Ada Lovelace":
        fail(f"test send did not resolve contact variables: {stub.calls[0]['components']}")
    if (await client.get("/broadcasts")).json()["total"] != before:
        fail("a test send created a broadcast row")
    # A typed number works with or without its country code.
    typed_variables = {**VARIABLES, "body": {"1": "Ada", "2": "50%"}}
    for typed in ("98765 43210", "+91 98765 43210"):
        stub.calls.clear()
        response = await client.post("/broadcasts/test", json={"template_id": template_id, "variables": typed_variables, "phone": typed})
        if response.status_code != 200 or [c["to"] for c in stub.calls] != ["919876543210"]:
            fail(f"test send to {typed!r}: {response.status_code} {response.text[:200]}, {stub.calls}")

    # --- CSV export ---------------------------------------------------------
    response = await client.get(f"/broadcasts/{paused_id}/export.csv")
    lines = response.text.strip().splitlines()
    if response.status_code != 200 or not response.headers["content-type"].startswith("text/csv"):
        fail(f"export: {response.status_code} {response.headers.get('content-type')}")
    elif lines[0] != "phone,name,status,reason,message_id,error_code,error,updated_at" or len(lines) != 3:
        fail(f"export contents: {lines[:3]}")


async def opt_out_flow(client, stub, template_id, contact_ids, fail) -> None:
    from app.core.db import engine

    grace = "919000000001"

    # A STOP reply excludes the number from the next broadcast.
    response = await post_webhook(client, webhook_reply(grace, " stop "))
    if response.status_code != 200:
        fail(f"STOP webhook: {response.status_code} {response.text[:200]}")
    stub.calls.clear()
    created = await create(client, template_id=template_id)
    if created["broadcast"]["total"] != 2 or created.get("skipped") != 1:
        fail(f"an opted-out number was not counted as skipped: {created}")
    await drain()
    detail = (await client.get(f"/broadcasts/{created['broadcast']['id']}")).json()
    if detail["counts"] != {"SENT": 1, "SKIPPED": 1} or grace in {c["to"] for c in stub.calls}:
        fail(f"an opted-out number was messaged: {detail['counts']}")

    contacts = (await client.get("/contacts?limit=50")).json()["contacts"]
    flags = {c["name"]: c["opted_out"] for c in contacts}
    if not flags.get("Grace Hopper") or flags.get("Ada Lovelace"):
        fail(f"contacts list opt-out flags: {flags}")

    response = await client.post(
        "/broadcasts/test",
        json={"template_id": template_id, "variables": VARIABLES, "contact_id": contact_ids[1]},
    )
    if response.status_code != 409:
        fail(f"a test send to an opted-out contact should be 409, got {response.status_code}")

    # A sentence that merely contains "stop" is not an opt-out.
    await post_webhook(client, webhook_reply(grace, "START"))
    await post_webhook(client, webhook_reply(grace, "don't stop the sale"))

    # A STOP that arrives after scheduling still counts at send time.
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    scheduled = await create(client, template_id=template_id, scheduled_at=later)
    if scheduled["broadcast"]["total"] != 2:
        fail(f"START did not opt the number back in: {scheduled}")
    scheduled_id = scheduled["broadcast"]["id"]
    await post_webhook(client, webhook_reply(grace, "Stop promotions"))
    async with engine.begin() as conn:
        await conn.execute(
            sql_text("UPDATE broadcasts SET run_after=NOW() WHERE id=:id"), {"id": scheduled_id}
        )
    stub.calls.clear()
    await drain()
    detail = (await client.get(f"/broadcasts/{scheduled_id}")).json()
    if detail["counts"] != {"SENT": 1, "SKIPPED": 1} or grace in {c["to"] for c in stub.calls}:
        fail(f"a late opt-out was still messaged: {detail['counts']}")

    # Manual toggle from the contacts list, both ways.
    response = await client.delete(f"/contacts/{contact_ids[1]}/opt-out")
    if response.status_code != 200:
        fail(f"manual opt-in: {response.status_code} {response.text[:200]}")
    response = await client.put(f"/contacts/{contact_ids[0]}/opt-out")
    created = await create(client, template_id=template_id)
    if created["broadcast"]["total"] != 2 or created.get("skipped") != 1:
        fail(f"a manual opt-out was not honoured: {created}")
    await client.delete(f"/contacts/{contact_ids[0]}/opt-out")
    await drain()

    async def marketing_stopped() -> bool:
        async with engine.connect() as conn:
            return (await conn.execute(sql_text("SELECT marketing_stopped FROM opt_outs WHERE phone = :p"),
                                       {"p": grace})).scalar_one()

    # Stopping marketing in WhatsApp skips the number in marketing broadcasts.
    now = int(datetime.now(timezone.utc).timestamp())
    await post_webhook(client, webhook_preference(grace, "stop", now - 10))
    flags = {c["name"]: (c["opted_out"], c["marketing_stopped"])
             for c in (await client.get("/contacts?limit=50")).json()["contacts"]}
    if flags.get("Grace Hopper") != (False, True) or flags.get("Ada Lovelace") != (False, False):
        fail(f"contacts list should show a Meta marketing stop apart from opt-outs: {flags}")
    created = await create(client, template_id=template_id)
    if created.get("skipped") != 1:
        fail(f"a Meta marketing stop was not counted as skipped: {created}")
    stub.calls.clear()
    await drain()
    detail = (await client.get(f"/broadcasts/{created['broadcast']['id']}")).json()
    if detail["counts"] != {"SENT": 1, "SKIPPED": 1} or grace in {c["to"] for c in stub.calls}:
        fail(f"a Meta marketing stop was still messaged: {detail['counts']}")
    response = await client.post(
        "/broadcasts/test",
        json={"template_id": template_id, "variables": VARIABLES, "contact_id": contact_ids[1]},
    )
    if response.status_code != 409:
        fail(f"a marketing test send after a Meta stop should be 409, got {response.status_code}")

    # ...but not in utility broadcasts: Meta's preference covers marketing only.
    async with engine.begin() as conn:
        await conn.execute(sql_text("UPDATE templates SET category = 'UTILITY' WHERE id = :id"), {"id": template_id})
    try:
        created = await create(client, template_id=template_id)
        stub.calls.clear()
        await drain()
        if created.get("skipped") != 0 or grace not in {c["to"] for c in stub.calls}:
            fail(f"a Meta marketing stop blocked a utility broadcast: {created}")
        # Meta recategorizing the template to marketing before the send makes the stop apply.
        created = await create(client, template_id=template_id)
        async with engine.begin() as conn:
            await conn.execute(sql_text("UPDATE templates SET category = 'MARKETING' WHERE id = :id"), {"id": template_id})
        stub.calls.clear()
        await drain()
        if grace in {c["to"] for c in stub.calls}:
            fail("a template recategorized as marketing was still sent after a Meta marketing stop")
    finally:
        async with engine.begin() as conn:
            await conn.execute(sql_text("UPDATE templates SET category = 'MARKETING' WHERE id = :id"), {"id": template_id})

    # Provider time orders preferences; a newer resume clears the stop.
    await post_webhook(client, webhook_preference(grace, "resume", now - 60))
    if not await marketing_stopped():
        fail("a delayed older resume undid a newer marketing stop")
    await post_webhook(client, webhook_preference(grace, "resume", now - 5))
    if await marketing_stopped():
        fail("a newer resume did not clear the marketing stop")

    # A 131050 failure is Meta confirming the same stop.
    await post_webhook(client, webhook_failed(grace, 131050, now))
    if not await marketing_stopped():
        fail("a 131050 failure did not stop marketing to the number")
    async with engine.begin() as conn:
        await conn.execute(sql_text("UPDATE opt_outs SET marketing_stopped = FALSE WHERE phone = :p"), {"p": grace})


async def inbox_thread_flow(client, stub, template_id, fail) -> None:
    created = await create(client, template_id=template_id)
    parent_id = created["broadcast"]["id"]
    await drain()

    # Grace's inbox thread shows the broadcast as sent, by its owner's campaign name.
    listed = (await client.get("/inbox/conversations?q=Grace")).json().get("conversations", [])
    if not listed:
        fail("Grace's reply should have opened an inbox conversation")
        return
    thread = (await client.get(f"/inbox/conversations/{listed[0]['id']}/messages")).json()
    shown = [b for b in thread.get("broadcasts", []) if b["broadcast_id"] == parent_id]
    if [(b["name"], b["text"]) for b in shown] != [("Run", "Hi Grace Hopper, take 50% off until Sunday.")]:
        fail(f"the inbox thread should show the broadcast's sent text: {thread}")


async def seed() -> tuple[int, int, list[int]]:
    from app.core.db import engine

    # Numbers are unique: clear these two if an earlier run died before cleanup.
    async with engine.begin() as conn:
        digits = [country + number for _, country, number in CONTACTS]
        await conn.execute(sql_text("DELETE FROM contacts WHERE phone_digits = ANY(:d)"), {"d": digits})

    async with AsyncSession(engine) as session:
        user = User(**USER, password=hash_password(PASSWORD))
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
                created_by=user_id,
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

        SEEDED[:] = [c.id for c in contacts]
        return user_id, template.id, [c.id for c in contacts]


async def drop_audiences(user_id: int) -> None:
    """Delete the Redis audiences of every upload this user made."""
    from app.core.db import engine
    from app.core import audience

    async with engine.connect() as conn:
        uploads = (await conn.execute(
            sql_text("SELECT id FROM uploads WHERE uploaded_by = :id"), {"id": user_id})).scalars().all()
    for upload_id in uploads:
        await audience.drop(upload_id)


async def cleanup(user_id: int) -> None:
    from app.core.db import engine

    await drop_audiences(user_id)
    async with engine.begin() as conn:
        await conn.execute(sql_text("DELETE FROM broadcasts WHERE owner_id = :id"), {"id": user_id})
        await conn.execute(
            sql_text("DELETE FROM opt_outs WHERE waba_id = :waba"), {"waba": settings.meta_waba_id}
        )
        await conn.execute(sql_text("DELETE FROM uploads WHERE uploaded_by = :id"), {"id": user_id})
        await conn.execute(sql_text("DELETE FROM contacts WHERE created_by = :id"), {"id": user_id})
        await conn.execute(sql_text("DELETE FROM templates WHERE owner_id = :id"), {"id": user_id})
        await conn.execute(sql_text("DELETE FROM users WHERE id = :id"), {"id": user_id})


async def run() -> int:
    # Set before main is imported, so active_waba_id() and the seeded rows
    # agree on which WABA this run belongs to.
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_use_mm_lite = True
    # Webhooks are signed with it; never rely on a developer .env having one.
    settings.meta_app_secret = "broadcasts-test-secret"
    from app import main

    skip_rabbitmq()
    from app.core.db import init_db

    try:
        await init_db()
    except OSError as error:
        print(f"SKIP: no database ({type(error).__name__}). docker compose up -d db")
        return 0
    await use_clickhouse("openping_tests_broadcasts")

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
        await drop_clickhouse("openping_tests_broadcasts")

    for line in failures:
        print("FAIL", line)
    print(f"broadcasts: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

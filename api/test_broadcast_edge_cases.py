"""Broadcast edge cases against an isolated Postgres, with all sends mocked.

Run with DATABASE_URL pointing at an openping_tests database. Never uses the
running API worker's database or sends a live WhatsApp message.
"""

import asyncio
from collections import Counter
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts import sender
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp
from modules.contacts.model import Contact
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    seed, skip_rabbitmq, use_clickhouse, drop_clickhouse, webhook_statuses,
)


async def run():
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Use an isolated openping_tests database for this suite")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"phone-{RUN}"
    settings.meta_app_secret = "edge-case-test-secret"
    import main
    skip_rabbitmq()
    from modules.db import init_db

    await asyncio.gather(init_db(), init_db())
    await use_clickhouse("openping_tests_edge")
    owner_id, template_id, contact_ids = await seed()
    failures = []
    passed = []
    stub = SendStub()

    def check(label, condition):
        (passed if condition else failures).append(label)
        print(("ok   " if condition else "FAIL ") + label)

    async def campaign(client, **overrides):
        response = await client.post("/broadcasts", json={
            "name": "Edge case", "template_id": template_id,
            "contact_ids": [contact_ids[0]], "variables": VARIABLES, **overrides,
        })
        assert response.status_code == 200, response.text
        bid = response.json()["broadcast"]["id"]
        await drain()
        return bid, (await client.get(f"/broadcasts/{bid}")).json()

    def event(mid, status, **extra):
        return {"id": mid, "status": status, "recipient_id": "919876543210", "timestamp": "1", **extra}

    try:
        # Any accidentally unmocked Graph operation fails locally.
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text
                bid, detail = await campaign(client)
                mid = detail["recipients"][0]["message_id"]
                await post_webhook(client, webhook_statuses(event(mid, "read"), event(mid, "sent")))
                detail = (await client.get(f"/broadcasts/{bid}")).json()
                check("READ wins over a later SENT within one webhook batch", detail["counts"] == {"READ": 1})
                first_change = webhook_statuses(event(mid, "read"))
                first_change["entry"][0]["changes"] += webhook_statuses(event(mid, "sent"))["entry"][0]["changes"]
                await post_webhook(client, first_change)
                detail = (await client.get(f"/broadcasts/{bid}")).json()
                check("replayed status events across multiple changes stay idempotent", detail["counts"] == {"READ": 1})

                # Two webhooks at once, in either order: statuses are only
                # appended, and the strongest wins whichever lands last.
                await asyncio.gather(
                    post_webhook(client, webhook_statuses(event(mid, "delivered"))),
                    post_webhook(client, webhook_statuses(event(mid, "read"))),
                )
                detail = (await client.get(f"/broadcasts/{bid}")).json()
                check("concurrent status webhooks cannot regress READ", detail["counts"] == {"READ": 1})

                original_send = stub.send

                async def early_read(**kwargs):
                    response = await original_send(**kwargs)
                    frame = event(response["messages"][0]["id"], "read")
                    await post_webhook(client, webhook_statuses(frame))
                    return response

                with patch.object(whatsapp, "send_template_message", side_effect=early_read):
                    early_id, detail = await campaign(client, name="Webhook before send response")
                check("a delivery webhook before the send result is saved is retained", detail["counts"] == {"READ": 1})
                calls = len(stub.calls)
                response = await client.post(f"/broadcasts/{early_id}/retry")
                await drain()
                check("retry after an early webhook does not send again", response.json()["queued"] == 0 and len(stub.calls) == calls)

                async def early_failure(**kwargs):
                    response = await original_send(**kwargs)
                    frame = event(response["messages"][0]["id"], "failed", errors=[{"code": 131053, "title": "Attachment fetch failed"}])
                    await post_webhook(client, webhook_statuses(frame))
                    return response

                with patch.object(whatsapp, "send_template_message", side_effect=early_failure):
                    _, detail = await campaign(client, name="Failure before send response")
                check("an early provider failure and its code are retained", detail["counts"] == {"FAILED": 1} and detail["recipients"][0]["error_code"] == 131053)

                with patch.object(whatsapp, "send_template_message", new_callable=AsyncMock, return_value={"messages": []}):
                    unknown_id, detail = await campaign(client, name="Success without a message ID")
                    response = await client.post("/broadcasts/test", json={"template_id": template_id, "contact_id": contact_ids[0], "variables": VARIABLES})
                    check("a one-off test without a message ID reports an unknown outcome", response.status_code == 502 and "unknown" in response.json()["detail"])
                check("a success response without a message ID remains UNKNOWN", detail["counts"] == {"IN_FLIGHT": 1})
                calls = len(stub.calls)
                response = await client.post(f"/broadcasts/{unknown_id}/retry")
                await drain()
                check("UNKNOWN is never automatically resent", response.json()["queued"] == 0 and len(stub.calls) == calls)

                # Invalid signatures must not mutate an existing recipient.
                before = (await client.get(f"/broadcasts/{bid}")).json()["counts"]
                response = await client.post("/webhooks/whatsapp", json=webhook_statuses(event(mid, "failed")), headers={"x-hub-signature-256": "sha256=bad"})
                after = (await client.get(f"/broadcasts/{bid}")).json()["counts"]
                check("an invalid signature is rejected without changing delivery", response.status_code == 401 and after == before)

                # Confirmed receipt wins even when a failed event arrived
                # first. Stale acceptance/failure must not undo that proof.
                recovery_id, detail = await campaign(client, name="Reordered failure and delivery")
                recovery_mid = detail["recipients"][0]["message_id"]
                await post_webhook(client, webhook_statuses(event(recovery_mid, "failed", errors=[{"code": 131053, "title": "Old failure"}])))
                await post_webhook(client, webhook_statuses(event(recovery_mid, "read"), event(recovery_mid, "failed"), event(recovery_mid, "sent")))
                detail = (await client.get(f"/broadcasts/{recovery_id}")).json()
                row = detail["recipients"][0]
                check("confirmed delivery overrides stale failure and clears its error", row["status"] == "READ" and row["error"] is None and row["error_code"] is None)
                foreign_id, detail = await campaign(client, name="Callback from a different WABA")
                foreign_mid = detail["recipients"][0]["message_id"]
                payload = webhook_statuses(event(foreign_mid, "read"))
                payload["entry"][0]["id"] = "another-waba"
                response = await post_webhook(client, payload)
                detail = (await client.get(f"/broadcasts/{foreign_id}")).json()
                check("a callback for another WABA cannot update this recipient", response.status_code == 200 and detail["counts"] == {"SENT": 1})

                with patch.object(whatsapp, "send_template_message", new_callable=AsyncMock, side_effect=RuntimeError("Unexpected send failure")):
                    _, detail = await campaign(client, name="Unexpected send exception")
                check("an unexpected send exception is UNKNOWN rather than definitely failed", detail["counts"] == {"IN_FLIGHT": 1})

                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False),
                    base_url="http://tests", cookies=client.cookies,
                ) as invalid_client:
                    count_before = (await client.get("/broadcasts")).json()["total"]
                    for section in ("header", "body", "buttons"):
                        response = await invalid_client.post("/broadcasts", json={
                            "name": "Malformed variables", "template_id": template_id,
                            "contact_ids": [contact_ids[0]], "variables": {section: "not-an-object"},
                        })
                        check(f"invalid {section} variables return 422 before queuing", response.status_code == 422)
                    count_after = (await client.get("/broadcasts")).json()["total"]
                    check("invalid variable requests create no campaign rows", count_before == count_after)

                # One campaign spans two chunks and contains accepted,
                # locally invalid, permanently refused, throttled and unknown
                # recipients. Everything here is fake and fully mocked.
                async with AsyncSession(engine) as session:
                    contacts = [Contact(name=f"Edge person {i}", phone={"country_code": "91", "number": f"7{int(RUN, 16) % 10**5:05d}{i:04d}"}, created_by=owner_id) for i in range(80)]
                    session.add_all(contacts)
                    await session.commit()
                    for contact in contacts:
                        await session.refresh(contact)
                    mixed_contacts = [contact.id for contact in contacts]
                sender._CHUNK = 50  # so 80 contacts are two chunks
                response = await client.post("/broadcasts", json={
                    "name": "Mixed results across chunks", "template_id": template_id,
                    "contact_ids": mixed_contacts, "variables": VARIABLES,
                })
                assert response.status_code == 200, response.text
                mixed_id = response.json()["broadcast"]["id"]
                rows = (await client.get(f"/broadcasts/{mixed_id}")).json()["recipients"]
                permanent, unknown, missing, throttled = rows[:4]
                async with engine.begin() as conn:
                    # The name lives on the contact and on the upload's row for it.
                    await conn.execute(text("UPDATE contacts SET name='' WHERE id=:id"), {"id": missing["contact_id"]})
                    upload_id = (await conn.execute(text("SELECT upload_id FROM broadcasts WHERE id=:b"), {"b": mixed_id})).scalar_one()
                from modules.uploads import audience
                await audience._redis().hset(audience._keys(upload_id)[1], missing["contact_id"], "{}")
                stub.calls.clear()
                stub.fail_for = {permanent["phone"]}
                stub.unknown_for = {unknown["phone"]}
                stub.rate_limit_for = {throttled["phone"]}
                await drain()
                detail = (await client.get(f"/broadcasts/{mixed_id}")).json()
                check("mixed campaign preserves all five outcomes across the first chunk", detail["counts"] == {"SENT": 46, "FAILED": 2, "IN_FLIGHT": 1, "PENDING": 31})
                stub.rate_limit_for.clear()
                response = await client.post(f"/broadcasts/{mixed_id}/retry")
                await drain()
                detail = (await client.get(f"/broadcasts/{mixed_id}")).json()
                check("resume finishes pending chunks without retrying failed or unknown recipients", response.json()["queued"] == 31 and detail["counts"] == {"SENT": 77, "FAILED": 2, "IN_FLIGHT": 1})
                calls = Counter(call["to"] for call in stub.calls)
                check("only the explicit throttle is retried; accepted recipients are sent once", calls[throttled["phone"]] == 2 and calls[missing["phone"]] == 0 and all(count == 1 for phone, count in calls.items() if phone != throttled["phone"]))
                frames = []
                for i, row in enumerate(detail["recipients"]):
                    if row["status"] == "SENT":
                        frames += [event(row["message_id"], "read" if i % 2 else "delivered", recipient_id=row["phone"]), event(row["message_id"], "sent", recipient_id=row["phone"])]
                await post_webhook(client, webhook_statuses(*frames))
                detail = (await client.get(f"/broadcasts/{mixed_id}")).json()
                check("bulk delivery callbacks reconcile every accepted recipient without losing failures", detail["counts"].get("READ", 0) + detail["counts"].get("DELIVERED", 0) == 77 and detail["counts"].get("FAILED") == 2 and detail["counts"].get("IN_FLIGHT") == 1)
                stub.fail_for.clear()
                stub.unknown_for.clear()
    finally:
        await cleanup(owner_id)
        await drop_clickhouse("openping_tests_edge")
    print(f"broadcast edge cases: {len(passed)} passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

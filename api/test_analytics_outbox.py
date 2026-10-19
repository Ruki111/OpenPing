"""The sender and the webhook write analytics_outbox rows in their own transaction.

Run with DATABASE_URL pointing at an openping_tests database. Sends are
stubbed; nothing reaches Meta or ClickHouse.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_analytics_outbox.py
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    seed, skip_rabbitmq, webhook_statuses,
)

ADA, GRACE = "919876543210", "919000000001"


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_app_secret = "outbox-test-secret"
    import main
    skip_rabbitmq()
    from modules.db import engine, init_db

    await init_db()
    owner_id, template_id, contact_ids = await seed()
    failures = []
    stub = SendStub()

    def check(label, condition):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label)

    async def rows(where: str, **params) -> list[dict]:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(f"SELECT * FROM analytics_outbox WHERE waba_id = :waba AND {where} ORDER BY id"),
                {"waba": settings.meta_waba_id, **params},
            )
            return [dict(row) for row in result.mappings()]

    async def recipients(bid: int) -> dict[str, dict]:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT * FROM broadcast_recipients WHERE broadcast_id = :b"), {"b": bid}
            )
            return {row["phone"]: dict(row) for row in result.mappings()}

    async def create(client) -> int:
        response = await client.post("/broadcasts", json={
            "name": "Outbox", "template_id": template_id,
            "contact_ids": contact_ids, "variables": VARIABLES,
        })
        assert response.status_code == 200, response.text
        return response.json()["broadcast"]["id"]

    def event(mid, status, timestamp, **extra):
        return {"id": mid, "status": status, "recipient_id": ADA, "timestamp": str(timestamp), **extra}

    try:
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text

                # Sender: accepted and skipped (opted out after create).
                first = await create(client)
                async with engine.begin() as conn:
                    await conn.execute(
                        text("INSERT INTO opt_outs (waba_id, phone, source, created_at) VALUES (:w, :p, 'manual', now())"),
                        {"w": settings.meta_waba_id, "p": GRACE},
                    )
                await drain()
                sent = await recipients(first)
                accepted = await rows("recipient_id = :r", r=sent[ADA]["id"])
                check("accepted send writes one ACCEPTED row", [r["status"] for r in accepted] == ["ACCEPTED"])
                check(
                    "ACCEPTED row carries recipient, wamid and source",
                    accepted[0]["message_id"] == sent[ADA]["message_id"] and accepted[0]["source"] == "api",
                )
                skipped = await rows("recipient_id = :r", r=sent[GRACE]["id"])
                check("opted-out recipient writes SKIPPED", [r["status"] for r in skipped] == ["SKIPPED"])
                async with engine.begin() as conn:
                    await conn.execute(text("DELETE FROM opt_outs WHERE waba_id = :w"), {"w": settings.meta_waba_id})

                # Sender: rejected and unknown outcome.
                stub.fail_for, stub.unknown_for = {GRACE}, {ADA}
                second = await create(client)
                await drain()
                stub.fail_for, stub.unknown_for = set(), set()
                outcome = await recipients(second)
                failed = await rows("recipient_id = :r", r=outcome[GRACE]["id"])
                check(
                    "rejected send writes FAILED with Meta's code",
                    [(r["status"], r["error_code"]) for r in failed] == [("FAILED", 131026)],
                )
                check(
                    "unknown outcome (IN_FLIGHT) writes UNKNOWN",
                    outcome[ADA]["status"] == "IN_FLIGHT"
                    and [r["status"] for r in await rows("recipient_id = :r", r=outcome[ADA]["id"])] == ["UNKNOWN"],
                )

                # Webhook: every status kept, duplicates and played included.
                wamid = sent[ADA]["message_id"]
                response = await post_webhook(client, webhook_statuses(
                    event(wamid, "delivered", 1760860800, pricing={"category": "marketing", "billable": True}),
                    event(wamid, "delivered", 1760860800),
                    event(wamid, "read", 1760860900),
                    event(wamid, "played", 1760861000),
                    event(wamid, "sent", 1760860700),
                    event(wamid, "deleted", 1760861100),
                ))
                assert response.status_code == 200, response.text
                history = await rows("message_id = :m AND source = 'webhook'", m=wamid)
                check(
                    "webhook writes every known status, duplicates and late ones too",
                    sorted(r["status"] for r in history) == ["DELIVERED", "DELIVERED", "PLAYED", "READ", "SENT"],
                )
                check("webhook rows wait for the relay to resolve the recipient", all(r["recipient_id"] is None for r in history))
                delivered = next(r for r in history if r["status"] == "DELIVERED" and r["pricing_category"])
                check(
                    "webhook row keeps Meta's timestamp and pricing category",
                    delivered["event_ts"] == datetime.fromtimestamp(1760860800, timezone.utc)
                    and delivered["pricing_category"] == "marketing",
                )
                check("recipient status logic unchanged: READ", (await recipients(first))[ADA]["status"] == "READ")

                failed_hook = await post_webhook(client, webhook_statuses(event(
                    wamid, "failed", 1760861200,
                    errors=[{"code": 131047, "title": "Re-engagement message", "error_data": {"details": "More than 24 hours"}}],
                )))
                assert failed_hook.status_code == 200, failed_hook.text
                late_failure = await rows("message_id = :m AND status = 'FAILED'", m=wamid)
                check(
                    "failed webhook keeps the code and details",
                    [(r["error_code"], r["error"]) for r in late_failure] == [(131047, "More than 24 hours")],
                )

                # Same transaction: a failed commit keeps neither the status nor its event.
                before = len(await rows("message_id = :m", m=wamid))
                with patch.object(
                    AsyncSession, "commit", side_effect=IntegrityError("commit", {}, Exception("forced"))
                ):
                    rejected = await post_webhook(client, webhook_statuses(event(wamid, "read", 1760861300)))
                check("failed commit asks Meta to retry", rejected.status_code == 503)
                check("failed commit leaves no outbox row", len(await rows("message_id = :m", m=wamid)) == before)
    finally:
        await cleanup(owner_id)
        async with engine.connect() as conn:
            leftover = (await conn.execute(
                text("SELECT count(*) FROM analytics_outbox WHERE waba_id = :w"), {"w": settings.meta_waba_id}
            )).scalar_one()
        check("cleanup removes this run's outbox rows", leftover == 0)

    print(f"analytics outbox: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

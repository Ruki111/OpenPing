"""Broadcasts that predate the outbox are backfilled once and report correctly.

Also covers duplicates of the backfill, webhooks arriving after it, and
background merges. Needs the docker-compose ClickHouse and an
openping_tests PostgreSQL; uses its own ClickHouse database.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_analytics_backfill.py
"""

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.analytics import backfill, clickhouse, relay
from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    seed, skip_rabbitmq, webhook_statuses,
)

CH_DB = "openping_tests_backfill"
ADA, GRACE = "919876543210", "919000000001"


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_app_secret = "backfill-test-secret"
    import main
    skip_rabbitmq()
    from modules.db import engine, init_db

    await init_db()
    clickhouse.DATABASE = "default"
    await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
    await clickhouse.execute(f"CREATE DATABASE {CH_DB}")
    clickhouse.DATABASE = CH_DB
    assert await clickhouse.init_clickhouse()

    owner_id, template_id, contact_ids = await seed()
    failures = []
    stub = SendStub()

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def sql(statement: str, **params):
        async with engine.begin() as conn:
            return await conn.execute(text(statement), params)

    async def relay_all() -> None:
        while await relay.relay_once():
            pass

    async def backfill_all() -> int:
        done = 0
        while await backfill.backfill_once():
            done += 1
        return done

    def event(mid, status, timestamp):
        return {"id": mid, "status": status, "recipient_id": ADA, "timestamp": str(timestamp)}

    try:
        # Other leftovers in the shared test database must not be backfilled here.
        await sql("UPDATE broadcasts SET history_backfilled = TRUE WHERE NOT history_backfilled")
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text

                async def create() -> int:
                    response = await client.post("/broadcasts", json={
                        "name": "Backfill", "template_id": template_id,
                        "contact_ids": contact_ids, "variables": VARIABLES,
                    })
                    assert response.status_code == 200, response.text
                    return response.json()["broadcast"]["id"]

                async def report(bid):
                    return (await client.get(f"/broadcasts/{bid}/report")).json()["counts"]

                async def postgres(bid):
                    return (await client.get(f"/broadcasts/{bid}")).json()

                # Two campaigns sent "before the outbox existed": Ada accepted
                # then delivered, Grace rejected; Ada unknown, Grace opted out.
                stub.fail_for = {GRACE}
                old_sent = await create()
                await drain()
                stub.fail_for, stub.unknown_for = set(), {ADA}
                old_mixed = await create()
                # After create: an opt-out before it would leave Grace out entirely.
                await sql(
                    "INSERT INTO opt_outs (waba_id, phone, source, created_at) VALUES (:w, :p, 'manual', now())",
                    w=settings.meta_waba_id, p=GRACE,
                )
                await drain()
                stub.unknown_for = set()
                await sql("DELETE FROM opt_outs WHERE waba_id = :w", w=settings.meta_waba_id)
                ada = next(r for r in (await postgres(old_sent))["recipients"] if r["phone"] == ADA)["message_id"]
                await post_webhook(client, webhook_statuses(event(ada, "delivered", 1760860800)))
                # Make them history: no events ever reached ClickHouse.
                await sql("DELETE FROM analytics_outbox WHERE waba_id = :w", w=settings.meta_waba_id)
                await sql(
                    "UPDATE broadcasts SET history_backfilled = FALSE WHERE id IN (:a, :b)", a=old_sent, b=old_mixed
                )
                check("before backfill the report knows nothing", await report(old_sent) == {"PENDING": 2})

                # Backfill, merges stopped so everything sits in separate parts.
                await clickhouse.execute("SYSTEM STOP MERGES recipient_state")
                await clickhouse.execute("SYSTEM STOP MERGES message_events")
                check("backfill processes exactly the two old broadcasts", await backfill_all() == 2)
                rows = (await sql(
                    "SELECT status, count(*) FROM analytics_outbox WHERE waba_id = :w AND source = 'backfill' GROUP BY status",
                    w=settings.meta_waba_id,
                )).all()
                check(
                    "one outbox row per recipient, IN_FLIGHT written as UNKNOWN",
                    dict(rows) == {"DELIVERED": 1, "FAILED": 1, "UNKNOWN": 1, "SKIPPED": 1}, dict(rows),
                )
                check("a second run does nothing", await backfill_all() == 0)
                await relay_all()
                for bid, label in ((old_sent, "sent"), (old_mixed, "mixed")):
                    pg = (await postgres(bid))["counts"]
                    got = await report(bid)
                    check(f"old {label} broadcast: report equals PostgreSQL", got == pg, (got, pg))

                # Duplicate backfill: as if the flag were lost and it ran again.
                await sql("UPDATE broadcasts SET history_backfilled = FALSE WHERE id = :b", b=old_sent)
                await backfill_all()
                await relay_all()
                check("a repeated backfill changes nothing", await report(old_sent) == {"DELIVERED": 1, "FAILED": 1})

                # Late webhooks after the backfill.
                await post_webhook(client, webhook_statuses(event(ada, "read", 1760860900)))
                await post_webhook(client, webhook_statuses(event(ada, "sent", 1760860700), event(ada, "delivered", 1760860800)))
                await relay_all()
                pg = (await postgres(old_sent))["counts"]
                got = await report(old_sent)
                check("read after backfill wins; later sent/delivered don't undo it", got == pg == {"READ": 1, "FAILED": 1}, (got, pg))
                parts = await clickhouse.execute(
                    "SELECT count() FROM system.parts WHERE database = currentDatabase() AND table = 'recipient_state' AND active"
                )
                check("these results came from unmerged parts", int(parts) > 1, parts)

                # Background merges.
                await clickhouse.execute("SYSTEM START MERGES recipient_state")
                await clickhouse.execute("SYSTEM START MERGES message_events")
                await clickhouse.execute("OPTIMIZE TABLE recipient_state FINAL")
                await clickhouse.execute("OPTIMIZE TABLE message_events FINAL")
                for bid, label in ((old_sent, "sent"), (old_mixed, "mixed")):
                    pg = (await postgres(bid))["counts"]
                    check(f"after merges, old {label} broadcast still equals PostgreSQL", await report(bid) == pg)
                merged = await clickhouse.execute(
                    "SELECT count() FROM recipient_state WHERE broadcast_id IN ({a:UInt64}, {b:UInt64})",
                    params={"a": old_sent, "b": old_mixed},
                )
                check("after merges, one row per recipient", merged.strip() == "4", merged)

                # New broadcasts are never backfilled: their events already flow.
                new = await create()
                await drain()
                flag = (await sql("SELECT history_backfilled FROM broadcasts WHERE id = :b", b=new)).scalar_one()
                check("a new broadcast starts as already backfilled", flag is True and await backfill_all() == 0)
                await relay_all()
                pg = (await postgres(new))["counts"]
                check("a new broadcast reports from live events", await report(new) == pg == {"SENT": 2}, pg)
    finally:
        await clickhouse.execute("SYSTEM START MERGES")
        await cleanup(owner_id)
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")

    print(f"analytics backfill: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

"""Close-out hands finished broadcasts to ClickHouse and prunes PostgreSQL.

What a user sees (counts, recipient list, CSV, list page, report) must be the
same before and after. Needs the docker-compose ClickHouse and an
openping_tests PostgreSQL; uses its own ClickHouse database.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_analytics_closeout.py
"""

import asyncio
import csv
import io
import json
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.analytics import clickhouse, closeout, relay
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    seed, skip_rabbitmq, webhook_statuses,
)

CH_DB = "openping_tests_closeout"
ADA, GRACE = "919876543210", "919000000001"
# Fields the frontend and export read; ids and timestamps are compared apart.
SHOWN = ("id", "name", "phone", "status", "message_id", "error_code", "error", "error_label")


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_app_secret = "closeout-test-secret"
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

    async def pg_rows(bid: int) -> int:
        return (await sql("SELECT count(*) FROM broadcast_recipients WHERE broadcast_id = :b", b=bid)).scalar_one()

    def event(mid, status, timestamp):
        return {"id": mid, "status": status, "recipient_id": ADA, "timestamp": str(timestamp)}

    try:
        # Leftovers in the shared test database must not be closed out here.
        await sql("UPDATE broadcasts SET closed_out_at = now() WHERE closed_out_at IS NULL")
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text

                async def create(**extra) -> int:
                    response = await client.post("/broadcasts", json={
                        "name": "Close-out", "template_id": template_id,
                        "contact_ids": contact_ids, "variables": VARIABLES, **extra,
                    })
                    assert response.status_code == 200, response.text
                    return response.json()["broadcast"]["id"]

                async def view(bid: int) -> dict:
                    detail = (await client.get(f"/broadcasts/{bid}")).json()
                    listing = (await client.get("/broadcasts", params={"limit": 200})).json()["broadcasts"]
                    exported = (await client.get(f"/broadcasts/{bid}/export.csv")).text
                    return {
                        "counts": detail["counts"],
                        "outcome": detail["delivery_outcome"],
                        "recipients": [{k: r[k] for k in SHOWN} for r in detail["recipients"]],
                        "list_counts": next(b["counts"] for b in listing if b["id"] == bid),
                        "report": (await client.get(f"/broadcasts/{bid}/report")).json()["counts"],
                        # updated_at differs in format and source; compare the rest.
                        "csv": [row[:-1] for row in csv.reader(io.StringIO(exported))],
                    }

                async def age(*bids: int) -> None:
                    for bid in bids:
                        await sql("UPDATE broadcasts SET completed_at = :t WHERE id = :b",
                                  t=utcnow() - timedelta(days=31), b=bid)

                # A sent broadcast: Ada delivered then read, Grace rejected.
                stub.fail_for = {GRACE}
                sent = await create()
                await drain()
                stub.fail_for = set()
                ada = next(r for r in (await client.get(f"/broadcasts/{sent}")).json()["recipients"] if r["phone"] == ADA)
                await post_webhook(client, webhook_statuses(
                    event(ada["message_id"], "delivered", 1760860800), event(ada["message_id"], "read", 1760860900),
                ))
                # A cancelled broadcast whose recipients were never sent.
                cancelled = await create(scheduled_at=(utcnow() + timedelta(days=1)).isoformat())
                assert (await client.post(f"/broadcasts/{cancelled}/cancel")).status_code == 200
                await relay_all()
                before = {bid: await view(bid) for bid in (sent, cancelled)}
                check("before: sent broadcast is READ 1, FAILED 1", before[sent]["counts"] == {"READ": 1, "FAILED": 1})
                check("before: cancelled broadcast is PENDING 2", before[cancelled]["counts"] == {"PENDING": 2})

                # 1. Too recent: nothing happens.
                check("broadcasts finished under 30 days ago are left alone",
                      (await closeout.run_once())["closed"] == 0 and await pg_rows(sent) == 2)
                await age(sent, cancelled)

                # 2. An event still in the outbox: wait for the relay.
                await post_webhook(client, webhook_statuses(event(ada["message_id"], "read", 1760861000)))
                result = await closeout.run_once()
                check("a broadcast with events in the outbox waits", result["waiting"] == 1 and await pg_rows(sent) == 2, result)
                check("the other one is unaffected: closed and pruned",
                      result["closed"] == 1 and await pg_rows(cancelled) == 0, result)
                await relay_all()

                # 3. Reconcile mismatch: ClickHouse disagrees, nothing is deleted.
                bogus = {
                    "owner_id": owner_id, "broadcast_id": sent, "recipient_id": 987654321, "phone_number_id": "",
                    "template_name": "x", "phone": "1", "name": "", "message_id": None, "status": "READ",
                    "status_rank": 4, "source": "test", "event_ts": "2026-10-01 00:00:00.000",
                    "received_ts": "2026-10-01 00:00:00.000", "error_code": None, "error": None, "pricing_category": None,
                }
                await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=json.dumps(bogus))
                result = await closeout.run_once()
                check("a count mismatch stops close-out and keeps PostgreSQL rows",
                      result["mismatch"] == 1 and await pg_rows(sent) == 2, result)
                await clickhouse.execute("DELETE FROM message_events WHERE recipient_id = 987654321")
                await clickhouse.execute("DELETE FROM recipient_state WHERE recipient_id = 987654321")

                # 4. Close out and prune, merges stopped so snapshots sit apart.
                await clickhouse.execute("SYSTEM STOP MERGES recipient_state")
                result = await closeout.run_once()
                check("once fixed, it closes and its 2 recipients are pruned",
                      result["closed"] == 1 and result["pruned"] == 2, result)
                check("PostgreSQL rows are gone", await pg_rows(sent) == 0 and await pg_rows(cancelled) == 0)
                receipts = (await sql("SELECT count(*) FROM delivery_receipts WHERE message_id = :m", m=ada["message_id"])).scalar_one()
                check("their delivery receipts are gone too", receipts == 0)
                # The sent broadcast was snapshotted twice (the stopped run and
                # this one); the repeat has the same key and collapses.
                snapshots = await clickhouse.execute(
                    "SELECT count() FROM message_events FINAL WHERE source = 'closeout' AND broadcast_id IN ({a:UInt64}, {b:UInt64})",
                    params={"a": sent, "b": cancelled},
                )
                check("one snapshot row per recipient, the repeat collapsed", snapshots.strip() == "4", snapshots)

                after = {bid: await view(bid) for bid in (sent, cancelled)}
                for bid, label in ((sent, "sent"), (cancelled, "cancelled")):
                    for key in before[bid]:
                        check(f"after prune, {label} broadcast: {key} unchanged",
                              after[bid][key] == before[bid][key], (after[bid][key], before[bid][key]))

                # 5. Merges, and a second run, change nothing.
                await clickhouse.execute("SYSTEM START MERGES recipient_state")
                await clickhouse.execute("OPTIMIZE TABLE recipient_state FINAL")
                await clickhouse.execute("OPTIMIZE TABLE message_events FINAL")
                check("after merges: counts unchanged", (await view(sent))["counts"] == before[sent]["counts"])
                check("a second run does nothing", await closeout.run_once() == {"closed": 0, "waiting": 0, "mismatch": 0, "pruned": 0})

                # 6. Archived broadcasts can't be resumed.
                resumed = await client.post(f"/broadcasts/{sent}/retry")
                check("resume is refused with 409", resumed.status_code == 409, resumed.text)

                # 7. A webhook after the prune is accepted and changes nothing.
                late = await post_webhook(client, webhook_statuses(event(ada["message_id"], "delivered", 1760862000)))
                await relay_all()
                check("late webhook after prune: 200, report unchanged",
                      late.status_code == 200 and (await view(sent))["counts"] == before[sent]["counts"])

                # 8. Webhook between marking and pruning: that recipient waits.
                stub.fail_for = {GRACE}
                racing = await create()
                await drain()
                stub.fail_for = set()
                await relay_all()
                await age(racing)
                ada_wamid = next(r for r in (await client.get(f"/broadcasts/{racing}")).json()["recipients"] if r["phone"] == ADA)["message_id"]
                check("racing broadcast closes", await closeout.close_out(racing) == "closed")
                await post_webhook(client, webhook_statuses(event(ada_wamid, "read", 1760863000)))
                check("prune skips the recipient with a pending event", await closeout.prune_once() == 1 and await pg_rows(racing) == 1)
                await relay_all()
                check("after the relay it is pruned", await closeout.prune_once() == 1 and await pg_rows(racing) == 0)
                check("and its late READ reached the report",
                      (await client.get(f"/broadcasts/{racing}")).json()["counts"] == {"READ": 1, "FAILED": 1})

                # 9. ClickHouse down: archived detail is 503, the list still loads.
                url = settings.clickhouse_url
                settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
                try:
                    detail = await client.get(f"/broadcasts/{sent}")
                    listing = await client.get("/broadcasts")
                finally:
                    settings.clickhouse_url = url
                check("ClickHouse down: archived broadcast detail is 503", detail.status_code == 503)
                check("ClickHouse down: the list still loads", listing.status_code == 200)
    finally:
        await clickhouse.execute("SYSTEM START MERGES")
        await cleanup(owner_id)
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")

    print(f"analytics close-out: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

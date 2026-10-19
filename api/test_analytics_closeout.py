"""Close-out prunes the send list of finished broadcasts; ClickHouse serves the rest.

What a user sees of a sent broadcast (counts, recipient list, CSV, list
page, report) must be the same before and after. Needs the docker-compose
ClickHouse and an openping_tests PostgreSQL; uses its own ClickHouse database.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_analytics_closeout.py
"""

import asyncio
import csv
import io
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.analytics import closeout
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, drop_clickhouse, post_webhook,
    seed, skip_rabbitmq, use_clickhouse, webhook_statuses,
)

CH_DB = "openping_tests_closeout"
ADA, GRACE = "919876543210", "919000000001"
# Fields the frontend and export read; contact_id is not kept after the prune.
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
    await use_clickhouse(CH_DB)
    owner_id, template_id, contact_ids = await seed()
    failures = []
    stub = SendStub()

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def sql(statement: str, **params):
        async with engine.begin() as conn:
            return await conn.execute(text(statement), params)

    async def pg_rows(bid: int) -> int:
        return (await sql("SELECT count(*) FROM broadcast_recipients WHERE broadcast_id = :b", b=bid)).scalar_one()

    def event(mid, status, timestamp):
        return {"id": mid, "status": status, "recipient_id": ADA, "timestamp": str(timestamp)}

    try:
        # Leftovers in the shared test database must not be pruned here.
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
                before = {bid: await view(bid) for bid in (sent, cancelled)}
                check("before: sent broadcast is READ 1, FAILED 1", before[sent]["counts"] == {"READ": 1, "FAILED": 1})
                check("before: cancelled broadcast is PENDING 2", before[cancelled]["counts"] == {"PENDING": 2})

                # 1. Too recent: nothing happens.
                check("broadcasts finished under 30 days ago are left alone",
                      (await closeout.run_once())["closed"] == 0 and await pg_rows(sent) == 2)

                # 2. Old enough: closed and pruned, no reconciliation needed.
                await age(sent, cancelled)
                result = await closeout.run_once()
                check("both close and their 4 send-list rows are pruned",
                      result == {"closed": 2, "pruned": 4}, result)
                check("the send list is gone", await pg_rows(sent) == 0 and await pg_rows(cancelled) == 0)

                after = {bid: await view(bid) for bid in (sent, cancelled)}
                for key in before[sent]:
                    check(f"after prune, sent broadcast: {key} unchanged",
                          after[sent][key] == before[sent][key], (after[sent][key], before[sent][key]))
                # Never sent, so ClickHouse never heard of its recipients:
                # the counts stay, the (unsent) recipient rows go.
                check("after prune, cancelled broadcast still counts PENDING 2",
                      after[cancelled]["counts"] == after[cancelled]["report"] == {"PENDING": 2})
                check("a second run does nothing", await closeout.run_once() == {"closed": 0, "pruned": 0})

                # 3. Pruned broadcasts can't be resumed.
                resumed = await client.post(f"/broadcasts/{sent}/retry")
                check("resume is refused with 409", resumed.status_code == 409, resumed.text)

                # 4. A late webhook after the prune still counts.
                late = await post_webhook(client, webhook_statuses(event(ada["message_id"], "delivered", 1760862000)))
                check("late webhook after prune: 200, READ still wins",
                      late.status_code == 200 and (await view(sent))["counts"] == {"READ": 1, "FAILED": 1})

                # 5. ClickHouse down: pruned detail is 503, the list still loads.
                url = settings.clickhouse_url
                settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
                try:
                    detail = await client.get(f"/broadcasts/{sent}")
                    listing = await client.get("/broadcasts")
                finally:
                    settings.clickhouse_url = url
                check("ClickHouse down: pruned broadcast detail is 503", detail.status_code == 503)
                check("ClickHouse down: the list still loads", listing.status_code == 200)
    finally:
        await cleanup(owner_id)
        await drop_clickhouse(CH_DB)

    print(f"analytics close-out: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

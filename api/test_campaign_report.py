"""GET /broadcasts/{id}/report reads ClickHouse, and sending survives it being down.

Needs the docker-compose ClickHouse and an openping_tests PostgreSQL. Uses
its own ClickHouse database, openping_tests_report, dropped at the end.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_campaign_report.py
"""

import asyncio
import json
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.analytics import clickhouse
from modules.broadcasts import sender
from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp
from modules.broadcasts.controller import delivery_outcome
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    seed, skip_rabbitmq, webhook_statuses,
)

CH_DB = "openping_tests_report"
ADA, GRACE = "919876543210", "919000000001"


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_app_secret = "report-test-secret"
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

    def event(mid, status, timestamp):
        return {"id": mid, "status": status, "recipient_id": ADA, "timestamp": str(timestamp)}

    try:
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text

                async def report(bid):
                    return (await client.get(f"/broadcasts/{bid}/report")).json()

                async def dashboard(bid):
                    """What the frontend reads: detail and list counts."""
                    detail = (await client.get(f"/broadcasts/{bid}")).json()
                    listing = (await client.get("/broadcasts", params={"limit": 200})).json()["broadcasts"]
                    return detail, next(b["counts"] for b in listing if b["id"] == bid)

                stub.fail_for = {GRACE}
                response = await client.post("/broadcasts", json={
                    "name": "Report", "template_id": template_id,
                    "contact_ids": contact_ids, "variables": VARIABLES,
                })
                assert response.status_code == 200, response.text
                bid = response.json()["broadcast"]["id"]
                await drain()
                stub.fail_for = set()

                body = await report(bid)
                check("after sending: SENT 1, FAILED 1", body["counts"] == {"SENT": 1, "FAILED": 1}, body)
                detail, listed = await dashboard(bid)
                check("dashboard detail and list equal the report",
                      detail["counts"] == listed == body["counts"], (detail["counts"], listed))

                ada = next(r for r in detail["recipients"] if r["phone"] == ADA)["message_id"]
                await post_webhook(client, webhook_statuses(
                    event(ada, "delivered", 1760860800),
                    event(ada, "delivered", 1760860800),
                    event(ada, "read", 1760860900),
                    event(ada, "sent", 1760860700),
                    event(ada, "played", 1760861000),
                ))
                body = await report(bid)
                check("duplicate, late and played webhooks: READ 1, FAILED 1", body["counts"] == {"READ": 1, "FAILED": 1}, body)
                check("delivery outcome follows the counts",
                      body["delivery_outcome"] == delivery_outcome(body["counts"]) == "PARTIAL_FAILURE")
                check(
                    "cumulative totals: delivered 1 (via READ), read 1",
                    (body["delivered_total"], body["read_total"], body["total"]) == (1, 1, 2), body,
                )

                # Copies of every event, as a retried insert writes; the report must not move.
                copies = await clickhouse.execute(
                    "SELECT * FROM message_events WHERE broadcast_id = {b:UInt64} FORMAT JSONEachRow",
                    params={"b": bid},
                )
                await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=copies)
                check("replayed copies don't change the report", (await report(bid))["counts"] == {"READ": 1, "FAILED": 1})

                # Another broadcast's rows are not counted.
                stranger = {**json.loads(copies.splitlines()[0]), "broadcast_id": bid + 1_000_000, "contact_id": 999_999}
                await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=json.dumps(stranger))
                check("rows of another broadcast are ignored", (await report(bid))["counts"] == {"READ": 1, "FAILED": 1})

                missing = await client.get("/broadcasts/999999999/report")
                check("unknown or someone else's broadcast is 404", missing.status_code == 404)

                # Unknown outcome: shown as IN_FLIGHT, as the UI has always called it.
                stub.unknown_for = {ADA}
                response = await client.post("/broadcasts", json={
                    "name": "Unknown", "template_id": template_id,
                    "contact_ids": contact_ids, "variables": VARIABLES,
                })
                unknown = response.json()["broadcast"]["id"]
                await drain()
                stub.unknown_for = set()
                detail, _ = await dashboard(unknown)
                check("unknown send outcome reads IN_FLIGHT",
                      detail["counts"] == {"IN_FLIGHT": 1, "SENT": 1}, detail["counts"])
                check("and keeps the UNKNOWN delivery outcome", detail["delivery_outcome"] == "UNKNOWN")

                async def create(name):
                    response = await client.post("/broadcasts", json={
                        "name": name, "template_id": template_id,
                        "contact_ids": contact_ids, "variables": VARIABLES,
                    })
                    assert response.status_code == 200, response.text
                    return response.json()["broadcast"]["id"]

                async def row(bid):
                    async with engine.connect() as conn:
                        return (await conn.execute(text(
                            "SELECT status, sender_hold, error, in_flight FROM broadcasts WHERE id = :b"), {"b": bid})).one()

                # ClickHouse down when a send starts: nothing goes to Meta.
                calls = len(stub.calls)
                waiting = await create("ClickHouse down at start")
                url = settings.clickhouse_url
                settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
                try:
                    await drain()
                finally:
                    settings.clickhouse_url = url
                status_, hold, error, _ = await row(waiting)
                check("ClickHouse down: nothing is sent, the broadcast waits holding its number",
                      len(stub.calls) == calls and status_ == "QUEUED" and hold and "ClickHouse" in error,
                      (status_, hold, error))
                async with engine.begin() as conn:
                    await conn.execute(text("UPDATE broadcasts SET run_after = now() WHERE id = :b"), {"b": waiting})
                await drain()
                check("ClickHouse back: it sends and reports", len(stub.calls) == calls + 2
                      and (await report(waiting))["counts"] == {"SENT": 2})

                # ClickHouse lost after Meta accepted: stop, never resend.
                calls = len(stub.calls)
                lost = await create("ClickHouse lost mid-send")
                with patch.object(sender, "CLICKHOUSE_RETRY", timedelta(0)), patch.object(
                    clickhouse, "insert", new_callable=AsyncMock, side_effect=httpx.ConnectError("synthetic outage")
                ):
                    await drain()
                status_, _, error, in_flight = await row(lost)
                check("results not recorded: the broadcast stops as FAILED and says why",
                      status_ == "FAILED" and "ClickHouse" in error, (status_, error))
                check("the chunk stays in flight", sorted(in_flight) == sorted(contact_ids), in_flight)
                resumed = await client.post(f"/broadcasts/{lost}/retry")
                await drain()
                check("Resume sends nobody twice", resumed.json()["queued"] == 0 and len(stub.calls) == calls + 2)
                check("and records them UNKNOWN until Meta's webhooks say otherwise",
                      (await report(lost))["counts"] == {"IN_FLIGHT": 2}, (await report(lost))["counts"])
                lost_calls = stub.calls[-2:]
                await post_webhook(client, webhook_statuses(
                    *({"id": c["message_id"], "status": "delivered", "timestamp": "1760860800"} for c in lost_calls)))
                check("their webhooks settle them", (await report(lost))["counts"] == {"DELIVERED": 2})

                url = settings.clickhouse_url
                settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
                try:
                    down = await client.get(f"/broadcasts/{bid}/report")
                    detail = await client.get(f"/broadcasts/{bid}")
                    listing = (await client.get("/broadcasts", params={"limit": 200})).json()["broadcasts"]
                finally:
                    settings.clickhouse_url = url
                check("ClickHouse down: report is 503, not 500", down.status_code == 503)
                check("ClickHouse down: detail is 503, list still lists it without counts",
                      detail.status_code == 503 and next(b["counts"] for b in listing if b["id"] == bid) == {})

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as anonymous:
                check("needs a login", (await anonymous.get(f"/broadcasts/{bid}/report")).status_code == 401)
    finally:
        await cleanup(owner_id)
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")

    print(f"campaign report: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

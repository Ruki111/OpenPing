"""GET /broadcasts/{id}/report reads ClickHouse and agrees with PostgreSQL.

Needs the docker-compose ClickHouse and an openping_tests PostgreSQL. Uses
its own ClickHouse database, openping_tests_report, dropped at the end.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_campaign_report.py
"""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx

from modules.analytics import clickhouse, relay
from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp
from modules.broadcasts.controller import delivery_outcome
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    postgres_counts, seed, skip_rabbitmq, webhook_statuses,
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
    from modules.db import init_db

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

    async def relay_all() -> None:
        while await relay.relay_once():
            pass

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
                check("before the relay, both recipients are PENDING", body["counts"] == {"PENDING": 2}, body)
                detail, listed = await dashboard(bid)
                check("dashboard counts come from ClickHouse too (PENDING until relayed)",
                      detail["counts"] == listed == {"PENDING": 2}, (detail["counts"], listed))

                await relay_all()
                body, pg = await report(bid), await postgres_counts(bid)
                check("after the relay: SENT 1, FAILED 1", body["counts"] == {"SENT": 1, "FAILED": 1}, body)
                check("matches PostgreSQL's counts", body["counts"] == pg, (body["counts"], pg))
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
                await relay_all()
                body, pg = await report(bid), await postgres_counts(bid)
                check("duplicate, late and played webhooks: READ 1, FAILED 1", body["counts"] == {"READ": 1, "FAILED": 1}, body)
                check("still matches PostgreSQL's counts", body["counts"] == pg, (body["counts"], pg))
                check("same delivery outcome as PostgreSQL",
                      body["delivery_outcome"] == delivery_outcome(pg) == "PARTIAL_FAILURE")
                check(
                    "cumulative totals: delivered 1 (via READ), read 1",
                    (body["delivered_total"], body["read_total"], body["total"]) == (1, 1, 2), body,
                )

                # A relay replay writes copies; the report must not move.
                copies = await clickhouse.execute(
                    "SELECT * FROM message_events WHERE broadcast_id = {b:UInt64} FORMAT JSONEachRow",
                    params={"b": bid},
                )
                await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=copies)
                check("replayed copies don't change the report", (await report(bid))["counts"] == {"READ": 1, "FAILED": 1})

                # Another owner's rows under the same broadcast id are not counted.
                stranger = {**json.loads(copies.splitlines()[0]), "owner_id": owner_id + 1_000_000, "recipient_id": 999_999}
                await clickhouse.execute("INSERT INTO message_events FORMAT JSONEachRow", content=json.dumps(stranger))
                check("rows of another owner are ignored", (await report(bid))["counts"] == {"READ": 1, "FAILED": 1})

                missing = await client.get("/broadcasts/999999999/report")
                check("unknown or someone else's broadcast is 404", missing.status_code == 404)

                # Unknown outcome: shown as IN_FLIGHT, as PostgreSQL shows it.
                stub.unknown_for = {ADA}
                response = await client.post("/broadcasts", json={
                    "name": "Unknown", "template_id": template_id,
                    "contact_ids": contact_ids, "variables": VARIABLES,
                })
                unknown = response.json()["broadcast"]["id"]
                await drain()
                stub.unknown_for = set()
                await relay_all()
                detail, _ = await dashboard(unknown)
                pg = await postgres_counts(unknown)
                check("unknown send outcome reads IN_FLIGHT, equal to PostgreSQL",
                      detail["counts"] == pg == {"IN_FLIGHT": 1, "SENT": 1}, (detail["counts"], pg))
                check("and keeps the UNKNOWN delivery outcome", detail["delivery_outcome"] == "UNKNOWN")

                url = settings.clickhouse_url
                settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
                try:
                    down = await client.get(f"/broadcasts/{bid}/report")
                    detail, listed = await dashboard(bid)
                finally:
                    settings.clickhouse_url = url
                check("ClickHouse down: report is 503, not 500", down.status_code == 503)
                pg = await postgres_counts(bid)
                check("ClickHouse down: dashboard falls back to PostgreSQL counts",
                      detail["counts"] == listed == pg, (detail["counts"], listed, pg))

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

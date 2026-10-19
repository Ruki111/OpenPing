"""The relay moves outbox rows into ClickHouse without losing or double-counting.

Needs the docker-compose ClickHouse and an openping_tests PostgreSQL. Uses
its own ClickHouse database, openping_tests_relay, dropped at the end.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_analytics_relay.py
"""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.analytics import clickhouse, relay
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, post_webhook,
    seed, skip_rabbitmq, webhook_statuses,
)

CH_DB = "openping_tests_relay"
ADA, GRACE = "919876543210", "919000000001"


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    settings.meta_app_secret = "relay-test-secret"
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

    def check(label, condition):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label)

    async def ch(sql: str) -> str:
        return (await clickhouse.execute(sql)).strip()

    async def outbox(where: str = "TRUE", **params) -> list[dict]:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(f"SELECT * FROM analytics_outbox WHERE waba_id = :w AND {where} ORDER BY id"),
                {"w": settings.meta_waba_id, **params},
            )
            return [dict(row) for row in result.mappings()]

    async def statuses(bid: int) -> dict[int, str]:
        """The campaign report: one status per recipient, the highest rank."""
        out = await ch(
            "SELECT recipient_id, argMax(status, status_rank) FROM message_events "
            f"WHERE broadcast_id = {bid} GROUP BY recipient_id ORDER BY recipient_id"
        )
        return {int(line.split("\t")[0]): line.split("\t")[1] for line in out.splitlines() if line}

    async def relay_all() -> int:
        moved = total = await relay.relay_once()
        while moved:
            moved = await relay.relay_once()
            total += moved
        return total

    def event(mid, status, timestamp):
        return {"id": mid, "status": status, "recipient_id": ADA, "timestamp": str(timestamp)}

    try:
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text
                response = await client.post("/broadcasts", json={
                    "name": "Relay", "template_id": template_id,
                    "contact_ids": contact_ids, "variables": VARIABLES,
                })
                assert response.status_code == 200, response.text
                bid = response.json()["broadcast"]["id"]
                await drain()
                async with engine.connect() as conn:
                    recipients = {
                        row["phone"]: dict(row) for row in (await conn.execute(
                            text("SELECT id, phone, message_id FROM broadcast_recipients WHERE broadcast_id = :b"),
                            {"b": bid},
                        )).mappings()
                    }
                ada, grace = recipients[ADA], recipients[GRACE]
                early = f"wamid.{RUN}.early"
                unknown = f"wamid.{RUN}.unknown"
                await post_webhook(client, webhook_statuses(
                    event(ada["message_id"], "delivered", 1760860800),
                    event(ada["message_id"], "delivered", 1760860800),
                    event(ada["message_id"], "read", 1760860900),
                    event(early, "delivered", 1760860950),
                    event(unknown, "delivered", 1760861000),
                ))

                # 1. A normal pass.
                moved = await relay_all()
                check("relay moves the 2 sender rows and 3 resolvable webhook rows", moved == 5)
                left = await outbox()
                check(
                    "unresolved rows stay in the outbox",
                    sorted(r["message_id"] for r in left) == sorted([early, unknown]),
                )
                check(
                    "report: Ada READ, Grace ACCEPTED",
                    await statuses(bid) == {ada["id"]: "READ", grace["id"]: "ACCEPTED"},
                )
                row = await ch(
                    "SELECT owner_id, phone_number_id, template_name, phone, toUnixTimestamp(event_ts) "
                    f"FROM message_events WHERE recipient_id = {ada['id']} AND status = 'READ'"
                )
                check(
                    "rows carry owner, sending number, template, phone and Meta's time",
                    row.split("\t") == [str(owner_id), settings.meta_phone_number_id, f"b{RUN}_sale", ADA, "1760860900"],
                )
                check(
                    "Meta's duplicate delivered is one row after merge",
                    await ch(f"SELECT count() FROM message_events FINAL WHERE recipient_id = {ada['id']} AND status = 'DELIVERED'") == "1",
                )

                # 2. Early webhook: resolves once the sender's wamid is committed.
                async with engine.begin() as conn:
                    await conn.execute(
                        text("UPDATE broadcast_recipients SET message_id = :m WHERE id = :r"),
                        {"m": early, "r": grace["id"]},
                    )
                check("early webhook relays once its wamid is known", await relay_all() == 1)
                check("report: Grace DELIVERED", (await statuses(bid))[grace["id"]] == "DELIVERED")

                # 3. Crash after ClickHouse accepted the batch, before the delete.
                await post_webhook(client, webhook_statuses(event(early, "read", 1760861100)))
                real_execute = clickhouse.execute

                async def insert_then_crash(sql, **kwargs):
                    result = await real_execute(sql, **kwargs)
                    if sql.startswith("INSERT"):
                        raise RuntimeError("simulated crash before the outbox delete")
                    return result

                with patch.object(clickhouse, "execute", side_effect=insert_then_crash):
                    try:
                        await relay.relay_once()
                        crashed = False
                    except RuntimeError:
                        crashed = True
                check("crash raises out of the pass", crashed)
                check("crash leaves the batch in the outbox", len(await outbox("message_id = :m", m=early)) == 1)
                check("the batch is sent again", await relay_all() == 1)
                # Whether the raw copy is still visible depends on merge timing,
                # so only the guarantees are checked: FINAL and the report.
                final = await ch(f"SELECT count() FROM message_events FINAL WHERE recipient_id = {grace['id']} AND status = 'READ'")
                check("the copies collapse to one event", final == "1")
                check("report unaffected by the copy: Grace READ", (await statuses(bid))[grace["id"]] == "READ")

                # 4. ClickHouse down: nothing is lost, it drains on recovery.
                await post_webhook(client, webhook_statuses(event(ada["message_id"], "played", 1760861200)))
                url = settings.clickhouse_url
                settings.clickhouse_url = "http://openping:openping@127.0.0.1:1/"
                try:
                    await relay.relay_once()
                    down_raised = False
                except httpx.HTTPError:
                    down_raised = True
                finally:
                    settings.clickhouse_url = url
                check("ClickHouse down: the pass fails", down_raised)
                check("ClickHouse down: the event waits in the outbox", len(await outbox("status = 'PLAYED'")) == 1)
                check("ClickHouse back: it drains", await relay_all() == 1 and await outbox("status = 'PLAYED'") == [])

                # 5. Purge: only old rows that can't resolve are dropped.
                async with engine.begin() as conn:
                    await conn.execute(
                        text("UPDATE analytics_outbox SET received_ts = :old WHERE message_id = :m"),
                        {"old": utcnow() - timedelta(days=8), "m": unknown},
                    )
                    await conn.execute(text(
                        "INSERT INTO analytics_outbox (message_id, waba_id, status, source, event_ts, received_ts) "
                        "VALUES (:m, :w, 'DELIVERED', 'webhook', now(), now())"
                    ), {"m": f"wamid.{RUN}.recent", "w": settings.meta_waba_id})
                await relay.purge_unresolved()
                remaining = sorted(r["message_id"] for r in await outbox())
                check("purge drops the 8-day-old unresolved row only", remaining == [f"wamid.{RUN}.recent"])

                # 6. The background loop drains new events by itself.
                await post_webhook(client, webhook_statuses(event(ada["message_id"], "read", 1760861300)))
                task = asyncio.create_task(relay.run_forever())
                try:
                    for _ in range(50):
                        if not await outbox("status = 'READ'"):
                            break
                        await asyncio.sleep(0.1)
                    check("run_forever drains the outbox", await outbox("status = 'READ'") == [])
                    check("run_forever records its last success", relay.state["last_success"] is not None)
                finally:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

                # 7. Health endpoints.
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as anonymous:
                    public = await anonymous.get("/health")
                    detail = await anonymous.get("/health/analytics")
                check("/health stays minimal", public.status_code == 200 and public.json() == {"status": "ok"})
                body = detail.json()
                check(
                    "/health/analytics reports the outbox without a login",
                    detail.status_code == 200 and body["outbox_rows"] >= 1
                    and body["last_success_seconds"] is not None and body["last_error"] is None,
                )
    finally:
        await cleanup(owner_id)
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")

    print(f"analytics relay: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

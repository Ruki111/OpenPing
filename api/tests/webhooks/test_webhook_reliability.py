"""Webhook reliability with provider calls blocked; requires isolated openping_tests* PostgreSQL.
No app lifespan/consumers; --report PATH saves credential-free results."""

import argparse
import asyncio
import hashlib
import hmac
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi.responses import JSONResponse
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse_service as clickhouse
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.whatsapp import client_service as whatsapp
from tests.broadcasts.test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, seed,
    skip_rabbitmq, use_clickhouse, drop_clickhouse, webhook_statuses, drain_webhooks, queue_envelope,
)


async def run(report: Path | None = None) -> int:
    database = make_url(settings.database_url).database or ""
    if not database.startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to an isolated openping_tests database")

    settings.meta_access_token = "reliability-stub-token"
    settings.meta_waba_id = f"waba-reliability-{RUN}"
    settings.meta_phone_number_id = f"phone-reliability-{RUN}"
    settings.meta_app_secret = "reliability-test-secret"
    settings.meta_webhook_verify_token = "reliability-verify-token"
    settings.email_verification_required = False
    settings.meta_use_mm_lite = False

    import main
    from modules.db import init_db
    from modules.webhooks import controller

    skip_rabbitmq()

    await init_db()  # Database absence is a failure, never a successful skip.
    await use_clickhouse("openping_tests_reliability")
    owner_id, template_id, contact_ids = await seed()
    stub = SendStub()
    checks: list[dict] = []

    def check(name: str, condition: bool):
        checks.append({"name": name, "passed": bool(condition)})
        print(("ok   " if condition else "FAIL ") + name, flush=True)

    def encoded(payload: dict) -> bytes:
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def headers(raw: bytes) -> dict:
        digest = hmac.new(settings.meta_app_secret.encode(), raw, hashlib.sha256).hexdigest()
        return {"content-type": "application/json", "x-hub-signature-256": f"sha256={digest}"}

    def event(mid: str, state: str, **extra) -> dict:
        return {"id": mid, "status": state, "timestamp": "1792368000", **extra}

    async def post(client, payload, *, process=True):
        raw = encoded(payload)
        response = await client.post("/webhooks/whatsapp", content=raw, headers=headers(raw))
        if process:
            await drain_webhooks()
        return response

    async def receipt(mid: str):
        """The strongest status ClickHouse holds for a wamid, or None."""
        found = await clickhouse.execute(
            "SELECT argMax(tuple(status, error), tuple(status_rank, event_ts)) AS top FROM message_events "
            "WHERE message_id = {m:String} AND source = 'webhook' HAVING count() > 0 FORMAT JSONEachRow", params={"m": mid},
        )
        if not found.strip():
            return None
        status_, error = json.loads(found)["top"]
        return {"status": status_, "error": error}

    async def count_receipts(mid: str):
        """Stored copies of the wamid's strongest status: one, however often sent."""
        return int(await clickhouse.execute(
            "SELECT count() FROM message_events FINAL WHERE message_id = {m:String} AND status_rank = "
            "(SELECT max(status_rank) FROM message_events WHERE message_id = {m:String})", params={"m": mid},
        ))

    async def campaign(client):
        response = await client.post("/broadcasts", json={
            "name": "Webhook reliability", "template_id": template_id,
            "contact_ids": [contact_ids[0]], "variables": VARIABLES,
        })
        assert response.status_code == 200, response.text
        broadcast_id = response.json()["broadcast"]["id"]
        await drain()
        detail = (await client.get(f"/broadcasts/{broadcast_id}")).json()
        return broadcast_id, detail["recipients"][0]["message_id"]

    async def recipient_state(client, bid):
        response = await client.get(f"/broadcasts/{bid}")
        assert response.status_code == 200, response.text
        return response.json()

    try:
        with patch.object(whatsapp, "_request", new_callable=AsyncMock,
                          side_effect=AssertionError("Unexpected real provider request")), patch.object(
            whatsapp, "send_template_message", side_effect=stub.send
        ):
            transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://tests") as client:
                response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
                assert response.status_code == 200, response.text

                query = {"hub.mode": "subscribe", "hub.verify_token": settings.meta_webhook_verify_token, "hub.challenge": "123456789"}
                response = await client.get("/webhooks/whatsapp", params=query)
                check("GET verification echoes the exact challenge", response.status_code == 200 and response.content == b"123456789")
                response = await client.get("/webhooks/whatsapp", params={**query, "hub.verify_token": "wrong"})
                check("GET verification rejects an invalid token", response.status_code == 403)
                response = await client.get("/webhooks/whatsapp", params={k: v for k, v in query.items() if k != "hub.challenge"})
                check("GET verification rejects a missing challenge", response.status_code == 400)

                bid, mid = await campaign(client)
                raw = encoded(webhook_statuses(event(mid, "read")))
                for name, body, signature in (
                    ("missing signature", raw, {}),
                    ("incorrect signature", raw, {"x-hub-signature-256": "sha256=" + "0" * 64}),
                    ("wrong signature prefix", raw, {"x-hub-signature-256": "sha1=" + "0" * 40}),
                    ("body changed after signing", raw + b" ", headers(raw)),
                ):
                    response = await client.post("/webhooks/whatsapp", content=body, headers=signature)
                    detail = await recipient_state(client, bid)
                    check(f"{name} is rejected without mutating delivery", response.status_code == 401 and detail["counts"] == {"SENT": 1})

                secret, app_env = settings.meta_app_secret, settings.app_env
                settings.meta_app_secret, settings.app_env = "", "production"
                try:
                    response = await client.post("/webhooks/whatsapp", content=raw)
                    check("production without an app secret fails closed", response.status_code == 503)
                finally:
                    settings.meta_app_secret, settings.app_env = secret, app_env

                duplicate = webhook_statuses(event(mid, "delivered"), event(mid, "delivered"))
                for _ in range(3):
                    assert (await post(client, duplicate)).status_code == 200
                detail = await recipient_state(client, bid)
                check("duplicates within and across callbacks keep one delivered recipient", detail["counts"] == {"DELIVERED": 1} and await count_receipts(mid) == 1)
                await post(client, webhook_statuses(event(mid, "read"), event(mid, "sent"), event(mid, "failed")))
                detail = await recipient_state(client, bid)
                check("out-of-order SENT and FAILED do not regress READ", detail["counts"] == {"READ": 1})

                replies = await asyncio.gather(*[
                    post(client, webhook_statuses(event(mid, state)))
                    for state in ("sent", "delivered", "read", "failed", "read", "delivered")
                ])
                detail = await recipient_state(client, bid)
                check("concurrent duplicate/reordered callbacks preserve READ", all(r.status_code == 200 for r in replies) and detail["counts"] == {"READ": 1} and await count_receipts(mid) == 1)

                unicode_mid = f"wamid.{RUN}.unicode"
                response = await post(client, webhook_statuses(event(unicode_mid, "failed", errors=[{"code": 131053, "error_data": {"details": "नमस्ते — attachment unavailable"}}])))
                stored = await receipt(unicode_mid)
                check("signed Unicode bytes retain the failure explanation", response.status_code == 200 and stored["error"] == "नमस्ते — attachment unavailable")

                retry_mid = f"wamid.{RUN}.transient"
                retry_payload = webhook_statuses(event(retry_mid, "delivered"))
                with patch.object(controller.clickhouse, "insert", new_callable=AsyncMock,
                                  side_effect=httpx.ConnectError("synthetic ClickHouse outage")):
                    response = await post(client, retry_payload, process=False)
                    try:
                        await drain_webhooks()
                        raise AssertionError("Expected archive failure")
                    except httpx.ConnectError:
                        pass
                check("ClickHouse outage buffers confirmed work without losing statuses", response.status_code == 200 and await receipt(retry_mid) is None)
                response = await post(client, retry_payload)
                check("redelivery after temporary failure persists the receipt", response.status_code == 200 and (await receipt(retry_mid))["status"] == "DELIVERED")

                commit_mid = f"wamid.{RUN}.commit"
                commit_payload = webhook_statuses(event(commit_mid, "read"))
                with patch.object(AsyncSession, "commit", new_callable=AsyncMock,
                                  side_effect=IntegrityError("test", {}, Exception("synthetic commit integrity failure"))):
                    response = await post(client, commit_payload, process=False)
                    try:
                        await drain_webhooks()
                        raise AssertionError("Expected commit failure")
                    except IntegrityError:
                        pass
                # Status rows may already be in ClickHouse; the redelivery below rewrites them idempotently.
                check("commit failure leaves confirmed work for worker retry", response.status_code == 200)
                response = await post(client, commit_payload)
                check("redelivery after failed commit persists exactly one receipt", response.status_code == 200 and (await receipt(commit_mid))["status"] == "READ" and await count_receipts(commit_mid) == 1)

                lost_ack_mid = f"wamid.{RUN}.lost-ack"
                async def lose_ack(scope, receive, send):
                    async def discard(_message):
                        pass
                    await main.app(scope, receive, discard)
                    await JSONResponse({"error": "simulated lost acknowledgment"}, status_code=503)(scope, receive, send)

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=lose_ack), base_url="http://tests") as lost:
                    response = await post(lost, webhook_statuses(event(lost_ack_mid, "read")))
                check("lost acknowledgment can follow a committed receipt", response.status_code == 503 and (await receipt(lost_ack_mid))["status"] == "READ")
                response = await post(client, webhook_statuses(event(lost_ack_mid, "read")))
                check("retry after lost acknowledgment is idempotent", response.status_code == 200 and await count_receipts(lost_ack_mid) == 1)

                # Batches: what the consumer takes from the queue at once.
                from modules.webhooks import worker_service as worker

                class Delivery:
                    def __init__(self, envelope):
                        self.body, self.acked, self.nacked = json.dumps(envelope).encode(), False, False

                    async def ack(self):
                        self.acked = True

                    async def nack(self, requeue):
                        self.nacked = requeue

                def resending():
                    """Capture what the worker queues again instead of RabbitMQ."""
                    resent = []
                    return resent, patch.object(worker, "_send", AsyncMock(side_effect=resent.append))

                def deliveries(*states):
                    mids = [f"wamid.{RUN}.batch-{uuid4().hex}" for _ in states]
                    found = []
                    for mid, state in zip(mids, states):
                        envelope = queue_envelope(encoded(webhook_statuses(event(mid, state))))
                        found.append(Delivery(envelope))
                    return mids, found

                inserts = []
                real_insert = clickhouse.insert

                async def counted(table, rows, **kwargs):
                    inserts.append(table)
                    return await real_insert(table, rows, **kwargs)

                mids, batch = deliveries("delivered", "read", "delivered")
                with patch.object(clickhouse, "insert", counted), patch.object(worker.asyncio, "sleep", AsyncMock()):
                    await worker.on_messages(batch)
                stored = [await receipt(m) for m in mids]
                check("a batch of three is stored with one status insert",
                      inserts == ["message_events"] and all(d.acked for d in batch)
                      and [s and s["status"] for s in stored] == ["DELIVERED", "READ", "DELIVERED"])

                mids, batch = deliveries("delivered", "read")
                batch[0].body = batch[0].body.replace(b'"digest": "', b'"digest": "0')
                resent, holding = resending()
                with patch.object(worker.asyncio, "sleep", AsyncMock()), holding:
                    await worker.on_messages(batch)
                check("one bad webhook is requeued alone, counting the try; the rest of its batch is stored",
                      [e["attempts"] for e in resent] == [1] and resent[0]["id"] == json.loads(batch[0].body)["id"]
                      and all(d.acked for d in batch) and (await receipt(mids[1]))["status"] == "READ")

                tired = Delivery({**json.loads(batch[0].body), "attempts": worker.MAX_ATTEMPTS - 1})
                resent, holding = resending()
                with patch.object(worker.asyncio, "sleep", AsyncMock()), holding:
                    await worker.on_messages([tired])
                check("a webhook failing its last try is dropped, not requeued", tired.acked and resent == [])

                mids, batch = deliveries("delivered", "read")

                async def statuses_down(table, rows, **kwargs):
                    if table == "message_events":
                        raise httpx.ConnectError("synthetic ClickHouse outage")
                    return await real_insert(table, rows, **kwargs)

                resent, holding = resending()
                with patch.object(clickhouse, "insert", statuses_down), patch.object(worker.asyncio, "sleep", AsyncMock()), holding:
                    await worker.on_messages(batch)
                lost = [await receipt(m) for m in mids]
                again = [Delivery(json.loads(d.body)) for d in batch]
                await worker.on_messages(again)
                check("ClickHouse down for a batch: all requeued without counting a try, then each stored once",
                      resent == [] and all(d.nacked and not d.acked for d in batch) and lost == [None, None]
                      and all(d.acked for d in again) and [await count_receipts(m) for m in mids] == [1, 1])

                late_bid, late_mid = await campaign(client)
                calls_before = len(stub.calls)
                detail = await recipient_state(client, late_bid)
                check("a missed callback stays awaiting delivery rather than inventing success", detail["counts"] == {"SENT": 1} and detail["delivery_outcome"] == "AWAITING_DELIVERY")
                response = await client.post(f"/broadcasts/{late_bid}/retry")
                await drain()
                check("ordinary resume does not resend a message with a missed callback", response.status_code == 200 and response.json()["queued"] == 0 and len(stub.calls) == calls_before)
                await post(client, webhook_statuses(event(late_mid, "read")))
                await engine.dispose()  # Subsequent assertions use fresh DB connections.
                detail = await recipient_state(client, late_bid)
                check("late callback reconciles a completed campaign durably", detail["counts"] == {"READ": 1} and (await receipt(late_mid))["status"] == "READ")
                await post(client, webhook_statuses(event(late_mid, "sent")))
                detail = await recipient_state(client, late_bid)
                check("receipt survives reconnection and a stale replay", detail["counts"] == {"READ": 1} and len(stub.calls) == calls_before)

                detail = await recipient_state(client, bid)
                check("callback replay never creates extra recipients", sum(detail["counts"].values()) == 1 and len(detail["recipients"]) == 1)
    finally:
        await cleanup(owner_id)
        await drop_clickhouse("openping_tests_reliability")
        await engine.dispose()

    result = {
        "tested_at_utc": datetime.now(timezone.utc).isoformat(),
        "suite": "test_webhook_reliability.py", "database": "isolated PostgreSQL",
        "provider_calls": "mocked; unexpected Graph requests blocked",
        "passed": sum(c["passed"] for c in checks),
        "failed": sum(not c["passed"] for c in checks), "checks": checks,
    }
    if report:
        report.write_text(json.dumps(result, indent=2) + "\n")
    print(f"webhook reliability: {result['passed']} passed, {result['failed']} failed")
    return int(result["failed"] > 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    raise SystemExit(asyncio.run(run(parser.parse_args().report)))

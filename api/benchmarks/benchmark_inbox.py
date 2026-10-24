"""Mixed-workload smoke benchmark with mocked Meta calls; requires openping_tests_inbox_load. Use
--contacts to scale; results do not certify production capacity."""
import argparse
import asyncio
import json
from pathlib import Path
import resource
import statistics
import time
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse_service as clickhouse
from modules.auth.security_utility import create_access_token
from modules.broadcasts import controller, sender_service as broadcast_sender, queue_service as broadcast_queue
from modules.broadcasts.model import Broadcast
from modules.contacts.model import Contact
from modules.db.session import engine, init_db
from modules.environment_variable_settings import settings
from modules.inbox import pending_service as pending, sender_service as inbox_sender
from modules.templates.model import utcnow
from modules.webhooks import worker_service as ingress
from modules.whatsapp import client_service as whatsapp
from modules.whatsapp.model import WhatsAppConnection
from modules.uploads.model import Upload
from tests.broadcasts.test_broadcasts_api import seed, use_clickhouse, drop_clickhouse, UNLIMITED, VARIABLES


def percentiles(values):
    ordered = sorted(values)
    return {"count": len(ordered), "p50_ms": round(statistics.median(ordered) * 1000, 2),
            "p95_ms": round(ordered[min(len(ordered)-1, int(len(ordered)*.95))] * 1000, 2), "max_ms": round(max(ordered)*1000, 2)}


async def run(count, report):
    if make_url(settings.database_url).database != "openping_tests_inbox_load":
        raise RuntimeError("Use the isolated openping_tests_inbox_load database")
    import main
    settings.meta_waba_id, settings.meta_phone_number_id = "load-waba", "load-number"
    settings.meta_access_token, settings.meta_app_secret = "stub-only", "stub-only-secret"
    from modules.whatsapp import connection_service as connections
    connections._configured.meta_credentials_source = "database"  # the seeded connection row, never the developer .env
    settings.jwt_secret_key = "load-only-secret-with-at-least-32-bytes"
    settings.inbox_replies_enabled = True
    settings.broadcast_rate_limit = 0
    settings.inbox_broadcast_slice_seconds = 1
    ingress.QUEUE = "openping.tests.inbox.load." + uuid4().hex
    await init_db()
    async with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in SQLModel.metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await use_clickhouse("openping_tests_inbox_load")
    actor, template_id, _ = await seed()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        session.add(WhatsAppConnection(waba_id=settings.meta_waba_id, phone_number_id=settings.meta_phone_number_id,
            access_token="stub", app_secret="stub", webhook_verify_token="stub", connected_by=actor))
        upload = Upload(file_name="Synthetic audience", uploaded_by=actor, status="DONE", contacts=count, rows_done=count)
        session.add(upload)
        await session.commit()
        upload_id = upload.id
        # Seed and link bounded batches, including when --contacts is very large.
        for offset in range(0, count, 1000):
            contacts = [Contact(name=f"Load {i}", phone={"country_code": "1", "number": f"8{i:09d}"}, created_by=actor)
                        for i in range(offset, min(count, offset + 1000))]
            session.add_all(contacts)
            await session.flush()
            await session.commit()
            from modules.uploads import audience_service as audience
            await audience.add(upload_id, [(c.id, {}) for c in contacts])
    calls, chat_times, publish_times, reads = 0, [], [], []
    async def broadcast_send(**kwargs):
        nonlocal calls
        phone = kwargs["to"]
        calls += 1
        await asyncio.sleep(.01)
        return {"messages": [{"id": "wamid.load." + phone}]}
    submitted = {}
    async def chat_send(payload, **kwargs):
        chat_times.append(time.perf_counter() - submitted[payload["text"]["body"]])
        await asyncio.sleep(.01)
        return {"messages": [{"id": "wamid.chat." + uuid4().hex}]}
    fixture = {"object": "whatsapp_business_account", "entry": [{"id": settings.meta_waba_id, "changes": [{"field": "messages",
        "value": {"metadata": {"phone_number_id": settings.meta_phone_number_id}, "messages": [{"id": "wamid.load.inbound", "from": "919876543210",
        "timestamp": str(int(utcnow().timestamp())), "type": "text", "text": {"body": "Load conversation"}}]}}]}]}
    raw = json.dumps(fixture).encode()
    async def accept_and_drain():
        for _ in range(20):
            before = time.perf_counter()
            await ingress.publish(raw)
            publish_times.append(time.perf_counter() - before)
        channel = await broadcast_queue.get_channel()
        queue = await ingress.declare(channel)
        backlog = queue.declaration_result.message_count
        async def consume_one():
            message = await queue.get(timeout=10)
            await ingress.process(json.loads(message.body))
            await message.ack()
        for _ in range(5):
            await asyncio.gather(*(consume_one() for _ in range(4)))
        return backlog
    try:
        with patch.object(whatsapp, "_request", new_callable=AsyncMock, side_effect=AssertionError("Real Meta calls blocked")), \
             patch.object(whatsapp, "send_template_message", side_effect=broadcast_send), \
             patch.object(whatsapp, "send_message", side_effect=chat_send), \
             patch.object(whatsapp, "get_sending_limits", new_callable=AsyncMock, return_value=UNLIMITED), \
             patch.object(controller, "publish_broadcast", new_callable=AsyncMock, return_value=False), \
             patch.object(broadcast_queue, "publish_replies", new_callable=AsyncMock, return_value=True):
            backlog = await accept_and_drain()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://load") as client:
                client.cookies.set(settings.jwt_cookie_name, create_access_token(actor))
                response = await client.get("/inbox/conversations")
                cid = response.json()["conversations"][0]["id"]
                response = await client.post("/broadcasts", json={"name": "Mixed workload", "template_id": template_id,
                    "upload_id": upload_id, "variables": VARIABLES})
                assert response.status_code == 200, response.text
                bid = response.json()["broadcast"]["id"]
                start = time.perf_counter()
                completed = asyncio.Event()
                async def campaign():
                    while not completed.is_set():
                        await broadcast_sender.run_broadcast(bid, sliced=True)
                        async with AsyncSession(engine) as session:
                            row = await session.get(Broadcast, bid)
                            if row.status == "COMPLETED":
                                completed.set()
                            elif row.status not in {"SENDING", "QUEUED"}:
                                raise AssertionError(f"Campaign failed: {row.status}")
                        await asyncio.sleep(.05)
                async def chats():
                    while not completed.is_set():
                        # The number's RabbitMQ reply job, run inline.
                        await inbox_sender.send_replies(settings.meta_phone_number_id)
                        await asyncio.sleep(.05)
                async def interact():
                    for i in range(8):
                        await asyncio.sleep(.25)
                        label = f"Interactive {i}"
                        submitted[label] = time.perf_counter()
                        response = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": label})
                        assert response.status_code == 202, response.text
                        for path in ("/inbox/conversations", f"/inbox/conversations/{cid}/messages"):
                            before = time.perf_counter()
                            r = await client.get(path)
                            assert r.status_code == 200, r.text
                            reads.append(time.perf_counter() - before)
                await asyncio.wait_for(asyncio.gather(campaign(), chats(), interact()), timeout=max(180, count / 10))
                while await pending.waiting(settings.meta_phone_number_id):
                    await inbox_sender.send_replies(settings.meta_phone_number_id)
                elapsed = time.perf_counter() - start
                assert calls == count, (calls, count)
                assert len(chat_times) == 8, len(chat_times)
                waiting = await pending.waiting(settings.meta_phone_number_id)
                sent = await clickhouse.execute("SELECT count(), uniqExact(contact_id) FROM message_events FINAL WHERE broadcast_id = {bid:UInt64} AND status = 'ACCEPTED'", params={"bid": bid})
                total, distinct = map(int, sent.split())
                assert total == distinct == count, (total, distinct, count)
                result = {"fixture": "single local host, mocked 10ms provider; isolated services", "campaign_contacts": count,
                    "campaign_calls": calls, "duplicate_campaign_calls": 0, "elapsed_seconds": round(elapsed, 2),
                    "interactive_dispatch": percentiles(chat_times), "list_and_thread_queries": percentiles(reads),
                    "broker_confirm": percentiles(publish_times), "max_sampled_webhook_backlog": backlog,
                    "remaining_send_jobs": waiting, "process_max_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024, 2),
                    "prefetch": 4, "media_workers": 2, "broadcast_slice_messages": 72,
                    "capacity_targets_validated": False}
                report.write_text(json.dumps(result, indent=2) + "\n")
                print(json.dumps(result, indent=2), flush=True)
    finally:
        channel = await broadcast_queue.get_channel()
        await channel.queue_delete(ingress.QUEUE)
        await broadcast_queue.close()
        await drop_clickhouse("openping_tests_inbox_load")
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contacts", type=int, default=1000)
    parser.add_argument("--report", type=Path, default=Path("/tmp/openping-inbox-load.json"))
    args = parser.parse_args()
    asyncio.run(run(args.contacts, args.report))

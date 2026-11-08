"""Inbox integration checks. Real isolated PostgreSQL/ClickHouse/RabbitMQ; Meta blocked.

DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests_inbox \
  .venv/bin/python -m tests.inbox.test_inbox

Never uses production tables, queue, files or credentials. No live WhatsApp sends.
"""
import asyncio
import base64
import hashlib
import hmac
import json
from datetime import timedelta
from pathlib import Path
import tempfile
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import clickhouse
from app.core.security import create_access_token
from app.core import queue as send_queue
from app.core.db import engine, init_db
from app.core.settings import settings
from app.core import inbox_pending as pending
from app.workers import inbox_sender as sender, inbox_worker as jobs
from app.repositories import inbox_storage as storage
from app.models.inbox import Conversation, MediaAsset, MessageKey
from app.models.templates import utcnow
from app.workers import webhook_worker as ingress
from app.core import whatsapp_client as whatsapp
from app.models.whatsapp import WhatsAppConnection
from tests.broadcasts.test_broadcasts_api import seed, UNLIMITED, use_clickhouse, drop_clickhouse


async def run():
    database = make_url(settings.database_url).database or ""
    if database != "openping_tests_inbox":
        raise RuntimeError("Use the isolated openping_tests_inbox database")
    from app import main
    settings.jwt_secret_key = "inbox-tests-secret-with-at-least-32-bytes"
    settings.meta_access_token = "inbox-test-token"
    settings.meta_app_secret = "inbox-test-secret"
    settings.meta_waba_id = "inbox-waba"
    settings.meta_phone_number_id = "inbox-number"
    settings.meta_use_mm_lite = False
    from app.core import whatsapp_connection as connections
    connections._configured.meta_credentials_source = "database"  # seeded connection row, never the developer .env
    settings.email_verification_required = False
    settings.inbox_replies_enabled = True
    settings.inbox_media_enabled = True
    settings.broadcast_rate_limit = 100
    ingress.QUEUE = f"openping.tests.inbox.{uuid4().hex}"
    await init_db()
    async with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in SQLModel.metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await use_clickhouse("openping_tests_inbox")
    from app.core.audience import _redis
    for leftover in await _redis().keys("openping_tests_inbox:inbox:*"):
        await _redis().delete(leftover)
    actor, template_id, contacts = await seed()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        connection = WhatsAppConnection(waba_id=settings.meta_waba_id, phone_number_id=settings.meta_phone_number_id,
            access_token="test", app_secret=settings.meta_app_secret, webhook_verify_token="test", connected_by=actor)
        session.add(connection)
        await session.commit()
    temp = tempfile.TemporaryDirectory(prefix="openping-inbox-tests-")
    settings.inbox_media_dir = temp.name
    checks = []
    def check(name, condition):
        checks.append({"name": name, "passed": bool(condition)})
        print(("ok   " if condition else "FAIL ") + name, flush=True)
        assert condition, name

    def payload(*messages, statuses=None, waba=None, number=None):
        return {"object": "whatsapp_business_account", "entry": [{"id": waba or settings.meta_waba_id,
            "changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": number or settings.meta_phone_number_id},
                "contacts": [{"wa_id": "919876543210", "profile": {"name": "Keep original contact name"}}],
                "messages": list(messages), "statuses": statuses or []}}]}]}

    def message(mid=None, body="Hello", phone="919876543210", timestamp=None, **extra):
        return {"id": mid or f"wamid.in.{uuid4().hex}", "from": phone, "timestamp": str(timestamp or int(utcnow().timestamp())),
                "type": "text", "text": {"body": body}, **extra}

    def envelope(data):
        raw = json.dumps(data).encode()
        return {"id": str(uuid4()), "body": base64.b64encode(raw).decode(), "digest": hashlib.sha256(raw).hexdigest(),
                "received_at": utcnow().isoformat(), "app_ref": "meta-primary", "waba": settings.meta_waba_id, "number": settings.meta_phone_number_id}

    async def process(data):
        item = envelope(data)
        await ingress.process(item)
        return item

    async def post(client, data):
        raw = json.dumps(data).encode()
        signature = hmac.new(settings.meta_app_secret.encode(), raw, hashlib.sha256).hexdigest()
        return await client.post("/webhooks/whatsapp", content=raw, headers={"x-hub-signature-256": f"sha256={signature}"})

    async def state(mid):
        async with AsyncSession(engine) as session:
            key = await session.get(MessageKey, mid)
            c = await session.get(Conversation, key.conversation_id)
        return storage.status((await storage.events(c, [mid]))[0].get(mid))

    async def dispatch(_mid=None):
        """The number's RabbitMQ reply job, run inline: sends every waiting reply."""
        return await sender.send_replies(settings.meta_phone_number_id)

    async def keys_in(cid):
        async with AsyncSession(engine) as session:
            return len((await session.exec(select(MessageKey.id).where(MessageKey.conversation_id == cid))).all())

    send_calls = []
    async def meta_send(body, **kwargs):
        send_calls.append(body)
        mid = "wamid.out." + uuid4().hex
        # A real early READ, committed in another connection before the POST response.
        await process(payload(statuses=[{"id": mid, "status": "read", "timestamp": str(int(utcnow().timestamp())),
            "biz_opaque_callback_data": body["biz_opaque_callback_data"]}]))
        return {"messages": [{"id": mid}]}

    try:
        with patch.object(whatsapp.WhatsApp, "request", new_callable=AsyncMock, side_effect=AssertionError("Unexpected real Meta call")), \
             patch.object(whatsapp, "get_sending_limits", new_callable=AsyncMock, return_value=UNLIMITED), \
             patch.object(whatsapp, "send_message", side_effect=meta_send), \
             patch.object(send_queue, "publish_replies", new_callable=AsyncMock, return_value=True) as publish_job:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                check("unauthenticated inbox access is rejected", (await client.get("/inbox/conversations")).status_code == 401)
                client.cookies.set(settings.jwt_cookie_name, create_access_token(actor))
                fixture = message("wamid.signed")
                check("invalid signature is rejected", (await client.post("/webhooks/whatsapp", json=payload(fixture))).status_code == 401)
                with patch.object(ingress, "publish", side_effect=RuntimeError("broker down")):
                    check("broker outage returns 503", (await post(client, payload(fixture))).status_code == 503)
                response = await post(client, payload(fixture))
                check("signed fixture is confirmed by RabbitMQ", response.status_code == 200)
                channel = await send_queue.get_channel()
                queue = await ingress.declare(channel)
                queued = await queue.get(timeout=5)
                env = json.loads(queued.body)
                check("original signed bytes survive the durable queue", base64.b64decode(env["body"]) == json.dumps(payload(fixture)).encode())
                with patch.object(clickhouse, "insert", side_effect=RuntimeError("archive unavailable")):
                    try:
                        await ingress.process(env)
                        raise AssertionError("expected archive failure")
                    except RuntimeError:
                        await queued.nack(requeue=True)
                # Simulate a worker restart by closing its broker connection and redelivering.
                await send_queue.close()
                channel = await send_queue.get_channel()
                queue = await ingress.declare(channel)
                queued = await queue.get(timeout=5)
                await ingress.process(json.loads(queued.body))
                await queued.ack()
                await asyncio.gather(process(payload(fixture)), process(payload(fixture)))
                listed = (await client.get("/inbox/conversations")).json()["conversations"]
                check("duplicate/restarted delivery creates one conversation and unread", len(listed) == 1 and listed[0]["unread_count"] == 1)
                cid = listed[0]["id"]
                response = await client.get(f"/inbox/conversations/{cid}/messages")
                check("signed inbound fixture appears once with original content", response.status_code == 200 and len(response.json()["messages"]) == 1 and response.json()["messages"][0]["content"]["text"] == "Hello")
                async with AsyncSession(engine) as session:
                    from app.models.contacts import Contact
                    contact = await session.get(Contact, contacts[0])
                    check("existing contact name is preserved", contact.name == "Ada Lovelace")
                rendered = response.json()["through_seq"]
                await process(payload(message(body="Racing inbound")))
                read = await client.post(f"/inbox/conversations/{cid}/read", json={"through_seq": rendered})
                check("read watermark cannot consume a later arrival", read.json()["unread_count"] == 1)
                read2 = await client.post(f"/inbox/conversations/{cid}/read", json={"through_seq": 0})
                check("shared read watermark is monotonic", read2.json()["read_seq"] == rendered)
                bad = message("wamid.malformed", text="bad shape")
                await process(payload(bad, message("wamid.neighbor", body="Valid neighbor")))
                async with AsyncSession(engine) as session:
                    keys = (await session.exec(select(MessageKey.wamid).where(MessageKey.wamid.in_(["wamid.malformed", "wamid.neighbor"])))).all()
                    check("malformed element is skipped while its neighbor commits", keys == ["wamid.neighbor"])
                opaque = await process(payload(message("wamid.opaque", phone="bsuid:abc-123")))
                async with AsyncSession(engine) as session:
                    key = (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.opaque"))).one()
                    c = await session.get(Conversation, key.conversation_id)
                    check("phone-less messages retain opaque identity without a contact", c.phone is None and c.contact_id is None)
                future_phone = "15556667777"
                await process(payload(message("wamid.future", phone=future_phone, timestamp=int((utcnow() + timedelta(days=2)).timestamp()))))
                async with AsyncSession(engine) as session:
                    c = (await session.exec(select(Conversation).where(Conversation.phone == future_phone))).one()
                    check("future provider time does not open a reply window", c.last_inbound_at is None)
                    from app.models.contacts import Contact
                    contact = await session.get(Contact, c.contact_id)
                    check("new contact is created with connection actor provenance", contact.created_by == actor and contact.phone_digits == future_phone)
                    contact_id = contact.id
                    c.contact_id = None  # as if first seen before contact linking was configured
                    session.add(c)
                    await session.commit()
                await process(payload(message("wamid.future-again", phone=future_phone)))
                async with AsyncSession(engine) as session:
                    relinked = (await session.exec(select(Conversation).where(Conversation.phone == future_phone))).one()
                    check("an unlinked conversation links its contact on the next inbound", relinked.contact_id == contact_id)
                await process(payload(message("wamid.foreign"), waba="foreign-waba"))
                async with AsyncSession(engine) as session:
                    check("foreign WABA payload is skipped", not (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.foreign"))).first())
                body = {"type": "text", "text": "Reply once"}
                mid = (await client.post(f"/inbox/conversations/{cid}/messages", json=body)).json()["message_id"]
                await asyncio.gather(dispatch(mid), dispatch(mid))
                check("concurrent dispatch makes one provider call", len(send_calls) == 1)
                check("early READ survives a later acceptance response", await state(mid) == "READ")
                async with AsyncSession(engine) as session:
                    keyrow = await session.get(MessageKey, mid)
                    wamid = keyrow.wamid
                await process(payload(statuses=[{"id": wamid, "status": "sent", "timestamp": "1"}]))
                check("late SENT never regresses READ", await state(mid) == "READ")
                changes = (await client.get(f"/inbox/conversations/{cid}/messages")).json()
                check("a reload shows the existing bubble's READ state", any(m["id"] == mid and m["state"] == "READ" for m in changes["messages"]))
                # A reply waits in Redis and publishes a job; the number's consumer sends it.
                publish_job.reset_mock()
                response = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Sent by the job"})
                looped = response.json()["message_id"]
                check("a sent reply shows QUEUED, waits in Redis and publishes a job", response.json()["state"] == "QUEUED" and await state(looped) == "QUEUED"
                      and await pending.waiting(settings.meta_phone_number_id) == 1 and publish_job.await_args.args == (settings.meta_phone_number_id,))
                from app.workers import broadcast_consumer as consumer
                class Job:
                    body = json.dumps({"inbox_replies": settings.meta_phone_number_id}).encode()
                    async def ack(self): pass
                await consumer._on_message(Job())
                check("the consumer's reply job sends it and clears Redis", await state(looped) == "READ" and await pending.waiting(settings.meta_phone_number_id) == 0
                      and not await pending.interrupted(settings.meta_phone_number_id))
                # Replies sent before attempts were dropped still match on their old callback.
                legacy = (await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Legacy"})).json()["message_id"]
                with patch.object(whatsapp, "send_message", new_callable=AsyncMock, return_value={"messages": [{"id": "wamid.legacy"}]}):
                    await dispatch(legacy)
                await process(payload(statuses=[{"id": "wamid.legacy", "status": "delivered", "timestamp": "1",
                    "biz_opaque_callback_data": f"inbox:v1:{cid}:{legacy}:old-attempt"}]))
                check("an old five-part callback still updates its reply", await state(legacy) == "DELIVERED")
                # A reply whose content can't be stored is not created at all.
                before_keys = await keys_in(cid)
                with patch.object(storage, "content", side_effect=httpx.ConnectError("CH down")):
                    lost = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Lost"})
                check("a reply whose content can't be stored is 503 and leaves nothing behind", lost.status_code == 503 and await keys_in(cid) == before_keys)
                # Redis down when queuing: the reply shows FAILED instead of waiting forever.
                with patch.object(pending, "add", side_effect=pending.RedisError("redis down")):
                    unqueued = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Unqueued"})
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                check("a reply Redis couldn't queue is 503 and shows FAILED", unqueued.status_code == 503
                      and any(m["content"]["text"] == "Unqueued" and m["state"] == "FAILED" for m in thread))
                # A dependency down before the Meta call leaves the reply waiting for the next job.
                response = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Retried"})
                retried = response.json()["message_id"]
                with patch.object(storage, "contents", side_effect=httpx.ConnectError("CH down")):
                    await dispatch(retried)
                check("a reply not yet sent stays waiting in Redis", await state(retried) == "QUEUED" and await pending.waiting(settings.meta_phone_number_id) == 1)
                publish_job.reset_mock()
                await jobs.nudge_replies()
                check("maintenance publishes a job while replies wait", publish_job.await_count == 1)
                await dispatch(retried)
                check("the next job sends it", await state(retried) == "READ" and await pending.waiting(settings.meta_phone_number_id) == 0)
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    c = await session.get(Conversation, cid)
                    c.last_inbound_at = utcnow() - timedelta(hours=25)
                    session.add(c); await session.commit()
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                check("closed service window rejects text", response.status_code == 409)
                before_keys = await keys_in(cid)
                response = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "template", "template_id": template_id,
                    "variables": {"body": {"1": "Ada"}}})
                check("template with missing values is 422 and leaves no message", response.status_code == 422 and await keys_in(cid) == before_keys)
                response = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "template", "template_id": template_id,
                    "variables": {"body": {"1": "Ada", "2": "50%"}, "buttons": {"0": "SAVE50"}}})
                check("approved template can be queued outside service window", response.status_code == 202)
                await dispatch(response.json()["message_id"])
                await process(payload(message(body="Window reopened")))
                response = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Ambiguous"})
                unknown = response.json()["message_id"]
                with patch.object(whatsapp, "send_message", side_effect=whatsapp.MetaApiError(502, {"error": {"message": "lost response"}})) as mock:
                    await dispatch(unknown); await dispatch(unknown)
                    check("ambiguous outcome is UNKNOWN and is never resent", await state(unknown) == "UNKNOWN" and mock.call_count == 1)
                # A worker that took a reply and died mid-call leaves it marked sending.
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                interrupted = response.json()["message_id"]
                await pending.take(settings.meta_phone_number_id)
                before = len(send_calls)
                await dispatch(interrupted)
                check("an interrupted send recovers UNKNOWN without HTTP", await state(interrupted) == "UNKNOWN" and len(send_calls) == before
                      and not await pending.interrupted(settings.meta_phone_number_id))
                # A status without callback data, before the provider response, is skipped.
                async def early_unmatched(body, **kwargs):
                    await process(payload(statuses=[{"id": "wamid.no-callback", "status": "read", "timestamp": "1"}]))
                    return {"messages": [{"id": "wamid.no-callback"}]}
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                no_callback = response.json()["message_id"]
                with patch.object(whatsapp, "send_message", side_effect=early_unmatched):
                    await dispatch(no_callback)
                check("an early status without callback data is skipped", await state(no_callback) == "ACCEPTED")
                # Later statuses without callback data match the reply by its Meta ID.
                await process(payload(statuses=[{"id": "wamid.no-callback", "status": "delivered", "timestamp": "2"}]))
                check("a delivered status without callback data updates the reply", await state(no_callback) == "DELIVERED")
                await process(payload(statuses=[{"id": "wamid.no-callback", "status": "read", "timestamp": "3"}]))
                check("a read status without callback data updates the reply", await state(no_callback) == "READ")
                reaction_target = "wamid.signed"
                await process(payload(message("wamid.reaction", type="reaction", reaction={"message_id": reaction_target, "emoji": "👍"})))
                reaction_page = (await client.get(f"/inbox/conversations/{cid}/messages")).json()
                check("incoming reactions refresh the target bubble", any(m.get("wamid") == reaction_target and (m.get("reaction") or {}).get("emoji") == "👍" for m in reaction_page["messages"]))
                # Private media persists independent of worker/API object lifetimes.
                pdf = b"%PDF-1.4\nprivate fixture\n%%EOF"
                response = await client.post("/inbox/media?kind=document", files={"file": ("private.pdf", pdf, "application/pdf")})
                check("bounded attachment upload succeeds", response.status_code == 201)
                aid = response.json()["id"]
                invalid_attachment = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Invalid asset reference", "asset_id": aid})
                check("media references cannot bypass attachment validation through text", invalid_attachment.status_code == 422)
                response = await client.get(f"/inbox/media/{aid}")
                check("authenticated private file survives a new storage instance", response.content == pdf and response.headers.get("x-content-type-options") == "nosniff")
                client.cookies.clear()
                check("attachment access requires authentication", (await client.get(f"/inbox/media/{aid}")).status_code == 401)
                client.cookies.set(settings.jwt_cookie_name, create_access_token(actor))
                response = await client.post("/inbox/media?kind=image", files={"file": ("fake.png", pdf, "image/png")})
                check("attachment MIME spoofing is rejected", response.status_code == 422)
                def png(depth, color):  # signature + IHDR header is all the check reads
                    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + (1).to_bytes(4, "big") * 2 + bytes([depth, color, 0, 0, 0]) + b"\x00" * 4
                deep = await client.post("/inbox/media?kind=image", files={"file": ("deep.png", png(16, 2), "image/png")})
                rgb = await client.post("/inbox/media?kind=image", files={"file": ("rgb.png", png(8, 2), "image/png")})
                check("16-bit PNG Meta would fail is rejected at upload; 8-bit RGB accepted", deep.status_code == 422 and rgb.status_code == 201)
                def jpeg(precision, components, sof=0xC0):  # SOI, padded APP1, fill byte, DHT, then the frame header
                    app = b"\xff\xe1" + (2 + 70000 % 65000).to_bytes(2, "big") + b"x" * (70000 % 65000)
                    frame = bytes([0xFF, sof]) + (8 + 3 * components).to_bytes(2, "big") + bytes([precision, 0, 1, 0, 1, components]) + b"\x11\x11\x00" * components
                    return b"\xff\xd8" + app + b"\xff\xff\xc4\x00\x02" + frame + b"\xff\xda\x00\x02\xff\xd9"
                uploads = {name: (await client.post("/inbox/media?kind=image", files={"file": (f"{name}.jpg", body, "image/jpeg")})).status_code
                    for name, body in {"rgb": jpeg(8, 3), "progressive": jpeg(8, 3, 0xC2), "cmyk": jpeg(8, 4), "gray": jpeg(8, 1),
                                       "12-bit": jpeg(12, 3), "no-frame": b"\xff\xd8\xff\xda\x00\x02\xff\xd9"}.items()}
                check("JPEG upload accepts 8-bit RGB only (CMYK, gray, 12-bit, frameless rejected)",
                      uploads == {"rgb": 201, "progressive": 201, "cmyk": 422, "gray": 422, "12-bit": 422, "no-frame": 422})
                outgoing_attachment = await client.post(f"/inbox/conversations/{cid}/messages", json={"type": "document", "asset_id": aid, "text": "Here is the file"})
                with patch.object(whatsapp.WhatsApp, "request", new_callable=AsyncMock, return_value={"id": "uploaded-document"}):
                    await dispatch(outgoing_attachment.json()["message_id"])
                check("outgoing attachment uses an uploaded provider ID and keeps READ", await state(outgoing_attachment.json()["message_id"]) == "READ" and send_calls[-1]["document"] == {"caption": "Here is the file", "id": "uploaded-document"})
                # Incoming attachments use a real streamed HTTP response with provider metadata mocked.
                pdf_hash = hashlib.sha256(pdf).hexdigest()
                incoming_media = message("wamid.incoming-media", type="document", document={"id": "provider-document", "mime_type": "application/pdf", "sha256": pdf_hash, "filename": "received.pdf"})
                await process(payload(incoming_media))
                async with AsyncSession(engine) as session:
                    media_key = (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.incoming-media"))).one()
                    incoming_asset = (await session.exec(select(MediaAsset).where(MediaAsset.message_id == media_key.id))).one()
                    incoming_aid = incoming_asset.id
                original_client = httpx.AsyncClient
                transport = httpx.MockTransport(lambda request: httpx.Response(200, content=pdf))
                with patch.object(whatsapp.WhatsApp, "request", new_callable=AsyncMock, return_value={"url": "https://lookaside.fbsbx.com/private", "mime_type": "application/pdf", "file_size": len(pdf), "sha256": pdf_hash}), \
                     patch("httpx.AsyncClient", side_effect=lambda **kwargs: original_client(transport=transport, **kwargs)):
                    await jobs.download_due()
                response = await client.get(f"/inbox/media/{incoming_aid}")
                check("incoming attachment streams to the durable private volume", response.status_code == 200 and response.content == pdf)
                changed_media = (await client.get(f"/inbox/conversations/{cid}/messages")).json()
                check("a reload shows the completed download", any(m.get("media", {}).get("state") == "READY" for m in changed_media["messages"] if m.get("media")))
                bad_media = message("wamid.bad-media", type="document", document={"id": "provider-bad-hash", "mime_type": "application/pdf", "sha256": "0" * 64})
                await process(payload(bad_media))
                with patch.object(whatsapp.WhatsApp, "request", new_callable=AsyncMock, return_value={"url": "https://lookaside.fbsbx.com/private", "mime_type": "application/pdf", "file_size": len(pdf)}), \
                     patch("httpx.AsyncClient", side_effect=lambda **kwargs: original_client(transport=transport, **kwargs)):
                    await jobs.download_due()
                async with AsyncSession(engine) as session:
                    bad_key = (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.bad-media"))).one()
                    bad_asset = (await session.exec(select(MediaAsset).where(MediaAsset.message_id == bad_key.id))).one()
                    check("checksum mismatch becomes a visible attachment failure", bad_asset.state == "FAILED")
                    bad_aid = bad_asset.id
                check("failed attachment can be explicitly retried", (await client.post(f"/inbox/media/{bad_aid}/retry")).status_code == 202)
                # Recheck the window at dispatch, after a reply was valid at admission.
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                late_window = response.json()["message_id"]
                async with AsyncSession(engine) as session:
                    c = await session.get(Conversation, cid)
                    c.last_inbound_at = utcnow() - timedelta(hours=25)
                    session.add(c); await session.commit()
                calls_before = len(send_calls)
                await dispatch(late_window)
                check("window is checked again at dispatch without contacting Meta", await state(late_window) == "FAILED" and len(send_calls) == calls_before)
                await process(payload(message(body="Fresh window")))
                # A Meta rejection, even a throttle, fails the reply; nothing retries it.
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                throttled = response.json()["message_id"]
                with patch.object(whatsapp, "send_message", side_effect=whatsapp.MetaApiError(429, {"error": {"code": 130429, "message": "explicit throttle"}})) as mock:
                    await dispatch(throttled); await dispatch(throttled)
                    check("a throttled reply is FAILED and never resent", await state(throttled) == "FAILED" and mock.call_count == 1)
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                check("a failed reply shows Meta's reason", any(m["id"] == throttled and (m["event"] or {}).get("error") == "Meta's throughput limit was hit — send again shortly" for m in thread))
                check("a throttled reply is offered Send again", any(m["id"] == throttled and m["resendable"] for m in thread))
                # The copy's content is written, then staging fails before its key commits.
                with patch.object(storage, "event", side_effect=RuntimeError("ClickHouse down")):
                    response = await client.post(f"/inbox/conversations/{cid}/messages", json={**body, "resend_of": throttled})
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                check("a resend that failed to stage still leaves the reply resendable", response.status_code == 503
                      and any(m["id"] == throttled and not m["resent"] and m["resendable"] for m in thread))
                response = await client.post(f"/inbox/conversations/{cid}/messages", json={**body, "resend_of": throttled})
                check("a retryable FAILED reply can be resent", response.status_code == 202)
                await dispatch(response.json()["message_id"])
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                again = await client.post(f"/inbox/conversations/{cid}/messages", json={**body, "resend_of": throttled})
                check("a reply already sent again shows Sent again, and a second resend is 409", again.status_code == 409
                      and any(m["id"] == throttled and m["resent"] and not m["resendable"] for m in thread))
                for code in (131026, 131050):
                    response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                    final = response.json()["message_id"]
                    with patch.object(whatsapp, "send_message", side_effect=whatsapp.MetaApiError(400, {"error": {"code": code, "message": "final"}})):
                        await dispatch(final)
                    thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                    response = await client.post(f"/inbox/conversations/{cid}/messages", json={**body, "resend_of": final})
                    check(f"a {code} reply is not offered Send again, and its resend is 409",
                          response.status_code == 409 and any(m["id"] == final and not m["resendable"] for m in thread))
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                gone = response.json()["message_id"]
                with patch.object(whatsapp, "send_message", side_effect=whatsapp.MetaApiError(429, {"error": {"code": 130429, "message": "throttle"}})):
                    await dispatch(gone)
                async with AsyncSession(engine) as session:
                    key = await session.get(MessageKey, gone)
                    key.expired = True
                    session.add(key); await session.commit()
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                check("an expired failed reply is not offered Send again", any(m["id"] == gone and m["state"] == "FAILED" and not m["resendable"] for m in thread))
                # Automation flow messages: in the thread before the send, so even the first status finds them.
                from app.services.inbox import queue_sent, settle_sent
                async def flow_step(*args, **kwargs):
                    async with AsyncSession(engine, expire_on_commit=False) as session:
                        return await (queue_sent if len(args) == 5 else settle_sent)(session, *args, **kwargs)
                other, sent, picked, refused_id = (str(uuid4()) for _ in range(4))
                buttons = {"type": "button", "body": {"text": "Hi Sir"}, "action": {"buttons": [{"type": "reply", "reply": {"id": "y", "title": "Yes"}}]}}
                skipped = await flow_step("other-number", "919876543210", other, "interactive", buttons)
                async with AsyncSession(engine) as session:
                    check("a flow message for another number stays out of the inbox", skipped is None and not await session.get(MessageKey, other))
                unread = next(c for c in (await client.get("/inbox/conversations")).json()["conversations"] if c["id"] == cid)["unread_count"]
                before_keys = await keys_in(cid)
                callback = await flow_step(settings.meta_phone_number_id, "+919876543210", sent, "interactive", buttons)
                again = await flow_step(settings.meta_phone_number_id, "919876543210", sent, "interactive", buttons)
                check("a flow message joins the contact's thread once, retries included, without counting as unread",
                      callback == again == f"inbox:v1:{cid}:{sent}" and await keys_in(cid) == before_keys + 1
                      and next(c for c in (await client.get("/inbox/conversations")).json()["conversations"] if c["id"] == cid)["unread_count"] == unread)
                check("a queued flow message shows QUEUED", await state(sent) == "QUEUED")
                await process(payload(statuses=[{"id": "wamid.flow-buttons", "status": "read", "timestamp": "10",
                                                 "recipient_id": "919876543210", "biz_opaque_callback_data": callback}]))
                check("a status that beats the send's answer still finds the flow message", await state(sent) == "READ")
                await flow_step(sent, "ACCEPTED", wamid="wamid.flow-buttons", kind="interactive", content=buttons)
                async with AsyncSession(engine) as session:
                    key = await session.get(MessageKey, sent)
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                shown = next(m for m in thread if m["id"] == sent)
                check("the send's answer keeps the earlier READ and binds the Meta ID",
                      await state(sent) == "READ" and key.wamid == "wamid.flow-buttons"
                      and shown["content"]["parts"]["buttons"] == ["Yes"] and not shown["resendable"])
                picture = {"id": "meta-media-1", "caption": "Pic"}
                await flow_step(settings.meta_phone_number_id, "919800000001", picked, "image", picture)
                await flow_step(picked, "ACCEPTED", wamid="wamid.flow-image", kind="image", content=picture)
                async with AsyncSession(engine) as session:
                    key = await session.get(MessageKey, picked)
                    fresh = await session.get(Conversation, key.conversation_id)
                    asset = (await session.exec(select(MediaAsset).where(MediaAsset.message_id == picked))).one()
                check("a flow message to a new number creates its conversation and contact", fresh.phone == "919800000001" and fresh.contact_id)
                check("a flow image is queued for download from Meta", asset.provider_id == "meta-media-1" and asset.kind == "image" and asset.state == "PENDING")
                await flow_step(settings.meta_phone_number_id, "919876543210", refused_id, "text", {"body": "Hi"})
                await flow_step(refused_id, "FAILED", error="Message undeliverable")
                thread = (await client.get(f"/inbox/conversations/{cid}/messages")).json()["messages"]
                refused = next(m for m in thread if m["id"] == refused_id)
                check("a refused flow message shows FAILED with the reason, without Send again",
                      refused["state"] == "FAILED" and refused["event"]["error"] == "Message undeliverable" and not refused["resendable"])
                stuck = str(uuid4())
                await flow_step(settings.meta_phone_number_id, "919876543210", stuck, "text", {"body": "Lost"})
                in_flight = await pending.flows_queued_before(utcnow() + timedelta(minutes=1))
                check("only flow messages whose send hasn't reported back are tracked", stuck in in_flight
                      and not {sent, picked, refused_id} & set(in_flight))
                await jobs.settle_abandoned_flows()
                check("a flow send still within its time isn't settled", await state(stuck) == "QUEUED")
                with patch.object(jobs, "ABANDONED_AFTER", timedelta(0)):
                    await jobs.settle_abandoned_flows()
                check("an abandoned flow send shows UNKNOWN, not queued forever",
                      await state(stuck) == "UNKNOWN" and stuck not in await pending.flows_queued_before(utcnow() + timedelta(minutes=1)))
                old_waba, old_number = settings.meta_waba_id, settings.meta_phone_number_id
                async with AsyncSession(engine) as session:
                    connection = (await session.exec(select(WhatsAppConnection))).one()
                    connection.waba_id, connection.phone_number_id = "different", "different"
                    session.add(connection); await session.commit()
                check("changed database connection hides old conversations despite stale settings", not (await client.get("/inbox/conversations")).json()["conversations"])
                check("changed connection cannot read old thread or media", (await client.get(f"/inbox/conversations/{cid}/messages")).status_code == 404 and (await client.get(f"/inbox/media/{aid}")).status_code == 404)
                settings.meta_waba_id, settings.meta_phone_number_id = old_waba, old_number
                async with AsyncSession(engine) as session:
                    connection = (await session.exec(select(WhatsAppConnection))).one()
                    connection.waba_id, connection.phone_number_id = old_waba, old_number
                    session.add(connection); await session.commit()
                # Consent ordering uses provider time; replay cannot undo a later STOP.
                now = int(utcnow().timestamp())
                await process(payload(message(body="STOP", timestamp=now - 1)))
                await process(payload(message(body="START", timestamp=now - 60)))
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=body)
                check("reordered START cannot clear newer suppression", response.status_code == 409)
                await process(payload(message(body="START", timestamp=now)))
                await process(payload(message(body="STOP", timestamp=now - 30)))
                from app.models.contacts import OptOut
                async with AsyncSession(engine) as session:
                    consent = (await session.exec(select(OptOut).where(OptOut.phone == "919876543210"))).one()
                check("a delayed older STOP cannot override the newer START", not consent.suppressed)
                # Meta's marketing preference blocks marketing templates only, never the conversation.
                def preference(value, timestamp):
                    return {"object": "whatsapp_business_account", "entry": [{"id": settings.meta_waba_id, "changes": [
                        {"field": "user_preferences", "value": {"messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": settings.meta_phone_number_id},
                            "user_preferences": [{"wa_id": "919876543210", "category": "marketing_messages",
                                                  "value": value, "timestamp": timestamp}]}}]}]}
                from app.models.templates import Template
                marketing = {"type": "template", "template_id": template_id}
                await process(preference("stop", now - 5))
                response = await client.post(f"/inbox/conversations/{cid}/messages", json=marketing)
                check("a Meta marketing stop blocks a marketing template reply", response.status_code == 409 and "marketing" in response.text)
                async def allowed(session, body):
                    try:
                        await sender.validate(session, await session.get(Conversation, cid), body)
                        return True
                    except HTTPException:
                        return False
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    check("a free-form reply stays allowed after a marketing stop",
                          await allowed(session, {"type": "text", "text": "Still here to help"}))
                    template = await session.get(Template, template_id)
                    template.category = "UTILITY"; session.add(template); await session.commit()
                    check("a utility template reply stays allowed after a marketing stop", await allowed(session, marketing))
                    template.category = "MARKETING"; session.add(template); await session.commit()
                await process(preference("resume", now - 60))
                check("a delayed older resume cannot undo a newer marketing stop",
                      (await client.post(f"/inbox/conversations/{cid}/messages", json=marketing)).status_code == 409)
                await process(preference("resume", now))
                async with AsyncSession(engine) as session:
                    resumed = await allowed(session, marketing)
                    consent = (await session.exec(select(OptOut).where(OptOut.phone == "919876543210"))).one()
                check("a newer resume allows marketing again, leaving keyword consent alone",
                      resumed and not consent.marketing_stopped and not consent.suppressed)
                # Meta delivering the same webhook again changes nothing.
                before = len(send_calls)
                await process(payload(fixture))
                async with AsyncSession(engine) as session:
                    count = (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.signed"))).all()
                    check("a duplicate webhook creates no duplicate inbound or automatic send", len(count) == 1 and len(send_calls) == before)
                # A reply quoting a broadcast shows the text that broadcast actually sent.
                from app.models.broadcasts import Broadcast
                from app.workers import broadcast_sender as legacy_sender
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    legacy = Broadcast(owner_id=actor, waba_id=settings.meta_waba_id, phone_number_id=settings.meta_phone_number_id,
                        name="Private legacy campaign", template_id=template_id, template_name="legacy", language="en", category="UTILITY", status="COMPLETED")
                    session.add(legacy); await session.commit()
                    legacy_id = legacy.id
                await legacy_sender._record([{"broadcast_id": legacy_id, "contact_id": contacts[0], "message_id": "wamid.legacy-quote",
                    "status": "ACCEPTED", "status_rank": 0, "source": "api", "phone_number_id": settings.meta_phone_number_id,
                    "event_ts": utcnow(), "received_ts": utcnow(), "error_code": None, "error": None, "pricing_category": None,
                    "text": "Diwali sale: 20% off today"}])
                await process(payload(message("wamid.legacy-reply", body="About that campaign", context={"id": "wamid.legacy-quote"})))
                page = (await client.get(f"/inbox/conversations/{cid}/messages")).json()
                quoted = next(m for m in page["messages"] if m["wamid"] == "wamid.legacy-reply")
                # A failing reply drain can't stall a broadcast slice.
                with patch.object(sender, "drain", side_effect=RuntimeError("reply path down")), \
                        patch.object(legacy_sender, "_send_chunk", AsyncMock(return_value=("done", 0))):
                    check("a reply failure doesn't break the broadcast chunk", await legacy_sender.send_chunk(legacy_id, None) == ("done", 0))
                check("a quoted broadcast shows its name and real sent text", quoted["quote"]["text"] == "Broadcast Private legacy campaign: Diwali sale: 20% off today")
                real_execute = clickhouse.execute
                async def broadcast_lookup_down(sql, **kwargs):
                    if "GROUP BY broadcast_id LIMIT 1" in sql:
                        raise httpx.ConnectError("clickhouse down")
                    return await real_execute(sql, **kwargs)
                with patch.object(clickhouse, "execute", side_effect=broadcast_lookup_down):
                    response = await client.get(f"/inbox/conversations/{cid}/messages")
                quoted = next(m for m in response.json()["messages"] if m["wamid"] == "wamid.legacy-reply") if response.status_code == 200 else None
                check("a failed broadcast lookup keeps the thread loading", quoted is not None and "unavailable" in quoted["quote"]["text"])
                from app.models.users import User
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    original = await session.get(User, actor)
                    other = User(**{**original.model_dump(exclude={"id"}), "email": "other-inbox-agent@tests.local"})
                    session.add(other); await session.commit()
                    other_actor = other.id
                client.cookies.set(settings.jwt_cookie_name, create_access_token(other_actor))
                page = (await client.get(f"/inbox/conversations/{cid}/messages")).json()
                quoted = next(m for m in page["messages"] if m["wamid"] == "wamid.legacy-reply")
                check("shared agents cannot see another actor's private campaign metadata", "Private legacy campaign" not in quoted["quote"]["text"] and "Diwali" not in quoted["quote"]["text"])
                client.cookies.set(settings.jwt_cookie_name, create_access_token(actor))
                # Expiry keeps message/key tombstones, so replay cannot resurrect content.
                async with AsyncSession(engine) as session:
                    expiring = (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.signed"))).one()
                    expiring.created_at = utcnow() - timedelta(days=410)
                    session.add(expiring)
                    await session.commit()
                await jobs.cleanup()
                await process(payload(fixture))
                async with AsyncSession(engine) as session:
                    expired = (await session.exec(select(MessageKey).where(MessageKey.wamid == "wamid.signed"))).one()
                    check("expired message tombstone survives replay", expired.expired)
                with patch.object(storage, "contents", side_effect=RuntimeError("CH down")):
                    check("history outage returns explicit 503", (await client.get(f"/inbox/conversations/{cid}/messages")).status_code == 503)
        print(f"\n{len(checks)} inbox checks passed", flush=True)
        Path("/tmp/openping-inbox-results.json").write_text(json.dumps(checks, indent=2))
    finally:
        try:
            channel = await send_queue.get_channel()
            await channel.queue_delete(ingress.QUEUE)
        finally:
            await send_queue.close()
            await drop_clickhouse("openping_tests_inbox")
            temp.cleanup()
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())

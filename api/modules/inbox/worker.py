"""Recoverable background work; PostgreSQL is the durable scheduler/outbox."""
import asyncio
from datetime import timedelta
import logging

import httpx
from sqlalchemy import delete, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.inbox import sender, storage
from modules.inbox.coordinator import sender_turn
from modules.inbox.model import Change, Conversation, Job, MediaAsset, MessageKey, PendingStatus, Receipt, SendIntent
from modules.inbox.service import active_scope, changed, enqueue, lock, project
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)


async def claim(kind=None):
    async with AsyncSession(engine, expire_on_commit=False) as session:
        query = select(Job).where(Job.state.in_(["PENDING", "RUNNING"]), Job.due_at <= utcnow())
        if kind:
            query = query.where(Job.kind.in_(kind))
        row = (await session.exec(query.order_by(Job.due_at, Job.id).limit(1).with_for_update(skip_locked=True))).first()
        if not row:
            return None
        row.state, row.attempts, row.generation = "RUNNING", row.attempts + 1, row.generation + 1
        row.due_at = utcnow() + timedelta(minutes=5)
        session.add(row)
        await session.commit()
        return row


async def finish(job, *, error=None, retry=False, delay=None):
    async with AsyncSession(engine) as session:
        await session.execute(update(Job).where(Job.id == job.id, Job.generation == job.generation, Job.state == "RUNNING").values(
            state="PENDING" if retry else "FAILED" if error else "DONE",
            due_at=utcnow() + timedelta(seconds=delay if delay is not None else min(300, 2 ** min(job.attempts, 8))), error=error))
        await session.commit()


async def run_job(job):
    if job.kind == "send":
        if not settings.inbox_replies_enabled:
            return False
        async with sender_turn(job.scope) as held:
            if not held:
                return False
            async with httpx.AsyncClient(timeout=30) as client:
                return await sender.dispatch(job.reference, client=client)
    if job.kind == "stage":
        async with AsyncSession(engine, expire_on_commit=False) as session:
            intent = await session.get(SendIntent, job.reference)
            if intent.state != "STAGING":
                return True
            key = await session.get(MessageKey, intent.message_id)
            await lock(session, "send-message", key.id)
            await session.refresh(intent)
            if intent.state != "STAGING":
                return True
            c = await session.get(Conversation, key.conversation_id)
            content = (await storage.contents(c, [key.id])).get(key.id)
            if not content:
                return False  # Safe staging repair cannot invent the missing request.
            await project(session, key)
            intent.state = "QUEUED"
            session.add(intent)
            await enqueue(session, "send", intent.id, key.phone_number_id)
            await session.commit()
        return True
    if job.kind == "correlate":
        from modules.webhooks.worker import elements
        import base64
        import json
        async with AsyncSession(engine, expire_on_commit=False) as session:
            pending = await session.get(PendingStatus, job.reference)
            if not pending or pending.resolved:
                return True
            receipt = await session.get(Receipt, pending.receipt_id)
            body = await storage.archive(receipt.id)
            if body is None:
                raise ValueError("Raw archive unavailable for unresolved status")
            payload = json.loads(base64.b64decode(body))
            for path, family, waba, number, value, item in elements(payload):
                if path == pending.path and family == "statuses":
                    if not await sender.apply_status(session, waba, number, item, receipt.received_at):
                        if job.attempts >= 10:
                            receipt.state = "QUARANTINED"
                            receipt.progress = {**receipt.progress, path: {"state": "QUARANTINED", "reason": "Unmatched provider identifier; retained for reconciliation"}}
                            session.add(receipt)
                            await session.commit()
                            raise ValueError("Unmatched provider identifier")
                        return False
                    pending.resolved = True
                    session.add(pending)
                    await session.commit()
                    return True
            raise ValueError("Unmatched callback element")
    if job.kind == "read":
        async with AsyncSession(engine) as session:
            c = await session.get(Conversation, job.reference)
            waba, number, connection = await active_scope(session)
            if not c or (c.waba_id, c.phone_number_id) != (waba, number):
                return True
            key = (await session.exec(select(MessageKey).where(MessageKey.conversation_id == c.id,
                MessageKey.direction == "IN", MessageKey.projected == True, MessageKey.expired == False,
                MessageKey.seq <= c.read_seq, MessageKey.wamid.is_not(None)).order_by(MessageKey.seq.desc()).limit(1))).first()
            if key and key.created_at > utcnow() - timedelta(days=30):
                from modules.whatsapp.connection import uses_environment
                token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
                await whatsapp.mark_message_read(key.wamid, phone_number_id=c.phone_number_id, access_token=token)
        return True
    if job.kind == "media":
        from modules.inbox.media import retrieve
        async with AsyncSession(engine, expire_on_commit=False) as session:
            asset = await session.get(MediaAsset, job.reference)
            if not asset or asset.state in {"READY", "EXPIRED"}:
                return True
        values = await retrieve(asset)
        async with AsyncSession(engine) as session:
            asset = await session.get(MediaAsset, job.reference)
            if asset.state == "EXPIRED":
                return True
            for key, value in values.items():
                setattr(asset, key, value)
            session.add(asset)
            if asset.message_id:
                key = await session.get(MessageKey, asset.message_id)
                c = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
                await changed(session, c, "media", key.id)
            await session.commit()
        return True
    if job.kind == "replay":
        from modules.webhooks.worker import process
        async with AsyncSession(engine) as session:
            receipt = await session.get(Receipt, job.reference)
            if not receipt or receipt.archive_expired:
                return True
            body = await storage.archive(receipt.id)
            if body is None:
                raise ValueError("Raw archive has expired")
            await process({"id": receipt.id, "body": body, "digest": receipt.digest, "app_ref": receipt.app_ref,
                "received_at": receipt.received_at.isoformat(), "waba": job.scope.split("/", 1)[0], "number": job.scope.split("/", 1)[1]})
        return True
    raise ValueError("Unknown job family")


async def tick(kinds=None):
    job = await claim(kinds)
    if not job:
        return False
    try:
        done = await run_job(job)
        await finish(job, retry=not done, delay=0.1 if not done and job.kind in {"send", "stage"} else None)
    except asyncio.CancelledError:
        # Lease expiry recovers it. A committed send attempt becomes UNKNOWN.
        raise
    except Exception as error:
        permanent = isinstance(error, ValueError) or (isinstance(error, whatsapp.MetaApiError) and error.status_code in {400, 404, 410})
        retry = not permanent and (job.attempts < 10 or job.kind in {"send", "stage"})
        if permanent and job.kind == "send":
            # A preparation rejection has no provider attempt. A recording error
            # after an attempt remains ambiguous and must never become resendable.
            async with AsyncSession(engine, expire_on_commit=False) as session:
                intent = await session.get(SendIntent, job.reference)
                if intent:
                    key = await session.get(MessageKey, intent.message_id)
                    await lock(session, "send-message", key.id)
                    await session.refresh(intent)
                    if intent.state in {"QUEUED", "IN_FLIGHT"}:
                        state = "UNKNOWN" if intent.attempt_id else "FAILED"
                        await storage.event(key, intent.attempt_id or "", "job-failure-" + job.id,
                            {"status": state, "error": "Attachment preparation or send bookkeeping failed: " + type(error).__name__})
                        intent.state = state
                        session.add(intent)
                        c = await session.get(Conversation, key.conversation_id)
                        await changed(session, c, "status", key.id)
                        await session.commit()
        logger.warning("Inbox job %s failed (%s), retry=%s", job.id, type(error).__name__, retry)
        await finish(job, error=type(error).__name__, retry=retry)
        if job.kind == "media" and not retry:
            async with AsyncSession(engine) as session:
                asset = await session.get(MediaAsset, job.reference)
                if asset and asset.state != "EXPIRED":
                    asset.state = "FAILED"
                    session.add(asset)
                    if asset.message_id:
                        key = await session.get(MessageKey, asset.message_id)
                        c = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
                        await changed(session, c, "media", key.id)
                    await session.commit()
    return True


async def cleanup():
    """Bounded cleanup; tombstones and unresolved receipts survive expiry."""
    from modules.inbox.media import LocalObjects
    async with AsyncSession(engine) as session:
        # SQL calendar intervals match ClickHouse's 13-month TTL.
        from sqlalchemy import text
        keys = (await session.exec(select(MessageKey).where(MessageKey.expired == False,
            MessageKey.created_at < text("now() - interval '13 months'")).limit(200))).all()
        for key in keys:
            key.expired = True
            session.add(key)
        assets = (await session.exec(select(MediaAsset).where(MediaAsset.state != "EXPIRED",
            or_expired_assets()).limit(100))).all()
        for asset in assets:
            LocalObjects().path(asset.object_key).unlink(missing_ok=True)
            asset.state = "EXPIRED"
            session.add(asset)
        receipts = (await session.exec(select(Receipt).where(Receipt.state == "COMPLETE", Receipt.archive_expired == False,
            Receipt.completed_at < utcnow() - timedelta(days=7)).limit(100).with_for_update(skip_locked=True))).all()
        for receipt in receipts:
            pending = (await session.exec(select(Job.id).where(Job.reference == receipt.id, Job.state != "DONE").limit(1))).first()
            pending_status = (await session.exec(select(PendingStatus.id).where(PendingStatus.receipt_id == receipt.id, PendingStatus.resolved == False).limit(1))).first()
            if pending or pending_status:
                continue
            await clickhouse.execute("ALTER TABLE webhook_archive DELETE WHERE receipt_id = {r:String} SETTINGS mutations_sync=1", params={"r": receipt.id})
            receipt.archive_expired = True
            session.add(receipt)
        old_changes = select(Change.id).where(Change.created_at < utcnow() - timedelta(days=7)).limit(1000)
        await session.execute(delete(Change).where(Change.id.in_(old_changes)))
        old_jobs = select(Job.id).where(Job.state == "DONE", Job.due_at < utcnow() - timedelta(days=7)).limit(1000)
        await session.execute(delete(Job).where(Job.id.in_(old_jobs)))
        from modules.inbox.model import ProviderRoute
        old_routes = select(ProviderRoute.id).where(ProviderRoute.created_at < text("now() - interval '13 months'")).limit(1000)
        await session.execute(delete(ProviderRoute).where(ProviderRoute.id.in_(old_routes)))
        await session.commit()
        # Object upload precedes metadata commit; reclaim interrupted uploads too.
        from itertools import islice
        from datetime import datetime, timezone
        objects = LocalObjects()
        for path in islice(objects.root.iterdir(), 500):
            if not path.is_file() or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) > utcnow() - timedelta(days=1):
                continue
            asset = await session.get(MediaAsset, path.name)
            if asset is None:
                path.unlink(missing_ok=True)


def or_expired_assets():
    from sqlalchemy import and_, or_, text
    return or_(MediaAsset.created_at < text("now() - interval '13 months'"),
               and_(MediaAsset.message_id.is_(None), MediaAsset.created_at < utcnow() - timedelta(days=1)))


async def loop(kinds):
    while True:
        if kinds == ["media"] and not settings.inbox_media_enabled:
            await asyncio.sleep(1)
            continue
        try:
            worked = await tick(kinds)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Inbox scheduler unavailable")
            worked = False
        await asyncio.sleep(0.05 if worked else 0.5)


async def maintenance():
    while True:
        try:
            await cleanup()
            from modules.inbox import backfill
            await backfill.tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Inbox cleanup failed")
        await asyncio.sleep(60)


async def run_forever():
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(loop(["send"]))
        tasks.create_task(loop(["read", "replay", "stage", "correlate"]))
        for _ in range(2):
            tasks.create_task(loop(["media"]))
        tasks.create_task(maintenance())

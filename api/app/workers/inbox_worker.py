"""Background work: PENDING media downloads, cleanup, and a nudge for replies still waiting in
Redis. Replies themselves are sent by the number's RabbitMQ consumer (see inbox/sender.py)."""
import asyncio
from datetime import timedelta
import logging

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import engine
from app.core.settings import settings
from app.core import inbox_pending as pending
from app.core import queue as send_queue
from app.repositories.inbox import InboxRepository
from app.services.inbox import active_scope, changed, settle_sent
from app.models.templates import utcnow
from app.core import whatsapp_client as whatsapp
from app.core.whatsapp_connection import uses_environment

logger = logging.getLogger(__name__)


async def nudge_replies():
    """Replies whose RabbitMQ job was lost (broker down when sent) still go out: publish again."""
    if not settings.inbox_replies_enabled:
        return
    async with AsyncSession(engine) as session:
        _, number, _ = await active_scope(session)
    if number and await pending.waiting(number):
        await send_queue.publish_replies(number)


async def download_due():
    """Claim one due incoming download. The claim pushes due_at out five minutes, so a worker
    that dies mid-download leaves it for another to pick up."""
    from app.utils.inbox_media import retrieve
    async with AsyncSession(engine, expire_on_commit=False) as session:
        repo = InboxRepository(session)
        asset = await repo.claim_due_download()
        if not asset:
            return False
        asset.attempts += 1
        asset.due_at = utcnow() + timedelta(minutes=5)
        repo.add(asset)
        await repo.commit()
    try:
        values, retry = await retrieve(asset), False
    except asyncio.CancelledError:
        raise
    except Exception as error:
        permanent = isinstance(error, ValueError) or (isinstance(error, whatsapp.MetaApiError) and not error.retryable)
        retry = not permanent and asset.attempts < 10
        logger.warning("Download of asset %s failed (%s), retry=%s", asset.id, type(error).__name__, retry)
        values = {"due_at": utcnow() + timedelta(seconds=min(300, 2 ** asset.attempts))} if retry else {"state": "FAILED"}
    async with AsyncSession(engine) as session:
        repo = InboxRepository(session)
        asset = await repo.lock_asset(asset.id)
        if asset.state != "PENDING":
            return True
        for name, value in values.items():
            setattr(asset, name, value)
        repo.add(asset)
        if asset.message_id and not retry:
            key = await repo.get_key(asset.message_id)
            c = await repo.lock_conversation(key.conversation_id)
            await changed(session, c, "media", key.id)
        await repo.commit()
    return True


async def acknowledge_read(cid):
    """Blue ticks for the newest message the team has read. Best effort: a failure is only logged."""
    try:
        async with AsyncSession(engine) as session:
            repo = InboxRepository(session)
            c = await repo.get_conversation(cid)
            waba, number, connection = await active_scope(session)
            if not c or (c.waba_id, c.phone_number_id) != (waba, number):
                return
            key = await repo.latest_read_inbound(c.id, c.read_seq)
            if key and key.created_at > utcnow() - timedelta(days=30):
                token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
                await whatsapp.mark_message_read(key.wamid, phone_number_id=c.phone_number_id, access_token=token)
    except Exception as error:
        logger.warning("Read acknowledgement for conversation %s failed (%s)", cid, type(error).__name__)


# ponytail: past the longest a flow send can take (3 attempts of up to 5 minutes, see
# SESSION_SEND_OPTIONS); raise it if those limits grow.
ABANDONED_AFTER = timedelta(minutes=30)


async def settle_abandoned_flows():
    """Flow messages whose send never reported back (the worker died, the attempt timed out, or the
    run was stopped between retries) show UNKNOWN instead of a pending clock forever."""
    for mid in await pending.flows_queued_before(utcnow() - ABANDONED_AFTER):
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await settle_sent(session, mid, "UNKNOWN", error="The send never finished; WhatsApp may or may not have it.")


async def cleanup():
    """Bounded cleanup; tombstones and unresolved receipts survive expiry."""
    from app.utils.inbox_media import LocalObjects
    async with AsyncSession(engine) as session:
        repo = InboxRepository(session)
        for key in await repo.keys_to_expire(200):
            key.expired = True
            repo.add(key)
        for asset in await repo.assets_to_expire(100):
            LocalObjects().path(asset.object_key).unlink(missing_ok=True)
            asset.state = "EXPIRED"
            repo.add(asset)
        await repo.commit()
        # Object upload precedes metadata commit; reclaim interrupted uploads too.
        from itertools import islice
        from datetime import datetime, timezone
        objects = LocalObjects()
        for path in islice(objects.root.iterdir(), 500):
            if not path.is_file() or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) > utcnow() - timedelta(days=1):
                continue
            asset = await repo.get_asset(path.name)
            if asset is None:
                path.unlink(missing_ok=True)


async def loop(work, enabled=lambda: True):
    while True:
        if not enabled():
            await asyncio.sleep(1)
            continue
        try:
            worked = await work()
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
            await nudge_replies()
            await settle_abandoned_flows()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Inbox cleanup failed")
        await asyncio.sleep(60)


async def run_forever():
    async with asyncio.TaskGroup() as tasks:
        for _ in range(2):
            tasks.create_task(loop(download_due, lambda: settings.inbox_media_enabled))
        tasks.create_task(maintenance())

"""Background work, found from the rows that are still unfinished: QUEUED or STAGING intents and
PENDING assets. There is no separate job table."""
import asyncio
from datetime import timedelta
import logging

from sqlalchemy import delete
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.inbox import sender, storage
from modules.inbox.coordinator import sender_turn
from modules.inbox.model import Change, Conversation, MediaAsset, MessageKey, SendIntent
from modules.inbox.service import active_scope, changed, lock, project
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)


async def send_due():
    """Each number's due replies, under its sender turn. True if any finished."""
    if not settings.inbox_replies_enabled:
        return False
    async with AsyncSession(engine) as session:
        numbers = (await session.exec(select(MessageKey.phone_number_id).distinct()
            .join(SendIntent, SendIntent.message_id == MessageKey.id)
            .where(SendIntent.state.in_(["QUEUED", "IN_FLIGHT"]), SendIntent.due_at <= utcnow()))).all()
    worked = False
    for number in numbers:
        async with sender_turn(number) as held:
            if held:
                worked = await sender.service_interactive(number) > 0 or worked
    return worked


async def repair_staging():
    """Finish replies whose request died after storing their content; a client retry with the
    same key would do the same. Without content there is nothing to send, so they wait."""
    async with AsyncSession(engine) as session:
        ids = (await session.exec(select(SendIntent.id).where(SendIntent.state == "STAGING",
            SendIntent.created_at < utcnow() - timedelta(minutes=1)).order_by(SendIntent.created_at.desc()).limit(100))).all()
    for intent_id in ids:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            intent = await session.get(SendIntent, intent_id)
            key = await session.get(MessageKey, intent.message_id)
            await lock(session, "send-message", key.id)
            await session.refresh(intent)
            if intent.state != "STAGING":
                continue
            c = await session.get(Conversation, key.conversation_id)
            if not (await storage.contents(c, [key.id])).get(key.id):
                continue
            await project(session, key)
            intent.state = "QUEUED"
            session.add(intent)
            await session.commit()


async def download_due():
    """Claim one due incoming download. The claim pushes due_at out five minutes, so a worker
    that dies mid-download leaves it for another to pick up."""
    from modules.inbox.media import retrieve
    async with AsyncSession(engine, expire_on_commit=False) as session:
        asset = (await session.exec(select(MediaAsset).where(MediaAsset.state == "PENDING", MediaAsset.due_at <= utcnow())
            .order_by(MediaAsset.due_at).limit(1).with_for_update(skip_locked=True))).first()
        if not asset:
            return False
        asset.attempts += 1
        asset.due_at = utcnow() + timedelta(minutes=5)
        session.add(asset)
        await session.commit()
    try:
        values, retry = await retrieve(asset), False
    except asyncio.CancelledError:
        raise
    except Exception as error:
        permanent = isinstance(error, ValueError) or (isinstance(error, whatsapp.MetaApiError) and error.status_code in {400, 404, 410})
        retry = not permanent and asset.attempts < 10
        logger.warning("Download of asset %s failed (%s), retry=%s", asset.id, type(error).__name__, retry)
        values = {"due_at": utcnow() + timedelta(seconds=min(300, 2 ** asset.attempts))} if retry else {"state": "FAILED"}
    async with AsyncSession(engine) as session:
        asset = (await session.exec(select(MediaAsset).where(MediaAsset.id == asset.id).with_for_update())).one()
        if asset.state != "PENDING":
            return True
        for name, value in values.items():
            setattr(asset, name, value)
        session.add(asset)
        if asset.message_id and not retry:
            key = await session.get(MessageKey, asset.message_id)
            c = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
            await changed(session, c, "media", key.id)
        await session.commit()
    return True


async def acknowledge_read(cid):
    """Blue ticks for the newest message the team has read. Best effort: a failure is only logged."""
    try:
        async with AsyncSession(engine) as session:
            c = await session.get(Conversation, cid)
            waba, number, connection = await active_scope(session)
            if not c or (c.waba_id, c.phone_number_id) != (waba, number):
                return
            key = (await session.exec(select(MessageKey).where(MessageKey.conversation_id == c.id,
                MessageKey.direction == "IN", MessageKey.projected == True, MessageKey.expired == False,
                MessageKey.seq <= c.read_seq, MessageKey.wamid.is_not(None)).order_by(MessageKey.seq.desc()).limit(1))).first()
            if key and key.created_at > utcnow() - timedelta(days=30):
                from modules.whatsapp.connection import uses_environment
                token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
                await whatsapp.mark_message_read(key.wamid, phone_number_id=c.phone_number_id, access_token=token)
    except Exception as error:
        logger.warning("Read acknowledgement for conversation %s failed (%s)", cid, type(error).__name__)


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
        old_changes = select(Change.id).where(Change.created_at < utcnow() - timedelta(days=7)).limit(1000)
        await session.execute(delete(Change).where(Change.id.in_(old_changes)))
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
            await repair_staging()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Inbox cleanup failed")
        await asyncio.sleep(60)


async def run_forever():
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(loop(send_due))
        for _ in range(2):
            tasks.create_task(loop(download_due, lambda: settings.inbox_media_enabled))
        tasks.create_task(maintenance())

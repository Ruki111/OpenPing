import hashlib
import json
import re
import calendar
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select

from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.inbox import storage
from modules.inbox.model import Change, Conversation, IdentityAlias, Job, MediaAsset, MessageKey
from modules.templates.model import utcnow
from modules.whatsapp.connection import get_connection, uses_environment


async def inbox_session():
    from modules.db.session import engine
    from sqlmodel.ext.asyncio.session import AsyncSession
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session

MEDIA_TYPES = {"image", "audio", "video", "document", "sticker"}


def stable(*parts):
    return str(uuid5(NAMESPACE_URL, json.dumps(parts)))


async def lock(session, *parts):
    # Transaction-scoped cross-process lock. Fixed digest, never Python hash().
    key = int.from_bytes(hashlib.sha256(json.dumps(parts).encode()).digest()[:8], "big", signed=True)
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def retention_cutoff(now=None):
    now = now or utcnow()
    months = now.year * 12 + now.month - 1 - 13
    year, month0 = divmod(months, 12)
    return now.replace(year=year, month=month0 + 1, day=min(now.day, calendar.monthrange(year, month0 + 1)[1]))


def provider_time(value, received_at):
    try:
        when = datetime.fromtimestamp(int(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    # Future or invalid timestamps are retained in content, never permissions.
    return when if datetime(2000, 1, 1, tzinfo=timezone.utc) <= when <= received_at else None


async def active_scope(session):
    connection = await get_connection(session)
    # Read the authoritative row on each access; another API process may have changed it.
    if connection and not uses_environment():
        return connection.waba_id, connection.phone_number_id, connection
    if not connection and not uses_environment() and settings.app_env == "production":
        return "", "", None
    return settings.meta_waba_id, settings.meta_phone_number_id, connection


async def contact_for(session, connection, phone, profile_name):
    contact = (await session.exec(select(Contact).where(Contact.phone_digits == phone))).first()
    actor = connection.connected_by if connection else None
    if uses_environment():
        actor = settings.inbox_contact_actor_id
    if contact is None and actor:
        # Generated phone_digits is the unique identity across ALL contacts.
        await session.execute(insert(Contact).values(
            name=profile_name or phone, phone={"country_code": "", "number": phone},
            created_by=actor,
        ).on_conflict_do_nothing())
        contact = (await session.exec(select(Contact).where(Contact.phone_digits == phone))).first()
    return contact.id if contact else None


async def conversation_for(session, waba, number, identity, profile_name="", *, phone=None):
    kind = "phone" if phone else "opaque"
    value = phone or identity
    if not value or len(value) > 256:
        raise ValueError("Missing or invalid sender identity")
    await lock(session, "identity", waba, number, kind, value)
    alias = (await session.exec(select(IdentityAlias).where(
        IdentityAlias.waba_id == waba, IdentityAlias.phone_number_id == number,
        IdentityAlias.kind == kind, IdentityAlias.value == value))).first()
    connection = await get_connection(session)
    if alias:
        conversation = await session.get(Conversation, alias.conversation_id)
        if phone and conversation.contact_id is None:
            # First seen while linking was unavailable (e.g. no actor configured).
            conversation.contact_id = await contact_for(session, connection, phone, profile_name)
        return conversation
    contact_id = await contact_for(session, connection, phone, profile_name) if phone else None
    conversation = Conversation(id=stable("conversation", waba, number, kind, value), waba_id=waba, phone_number_id=number, contact_id=contact_id,
                                phone=phone, profile_name=profile_name[:256],
                                connection_id=connection.id if connection else None)
    session.add(conversation)
    await session.flush()
    session.add(IdentityAlias(waba_id=waba, phone_number_id=number, kind=kind,
                              value=value, conversation_id=conversation.id))
    await session.flush()
    return conversation


async def scoped_conversation(session, cid, *, for_update=False):
    waba, number, _ = await active_scope(session)
    query = select(Conversation).where(Conversation.id == cid, Conversation.waba_id == waba,
                                       Conversation.phone_number_id == number)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    conversation = (await session.exec(query)).first()
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    return conversation


async def changed(session, conversation, kind, message_id=None):
    # UPDATE obtains/holds the row lock and increments the database value even
    # if this Session loaded the conversation before another worker committed.
    from sqlalchemy import update
    from sqlalchemy.orm.attributes import set_committed_value
    await session.flush()
    revision = (await session.execute(update(Conversation).where(Conversation.id == conversation.id)
        .values(revision=Conversation.revision + 1).returning(Conversation.revision))).scalar_one()
    set_committed_value(conversation, "revision", revision)
    session.add(Change(conversation_id=conversation.id, revision=revision,
                       kind=kind, message_id=message_id))
    # PostgreSQL delivers NOTIFY only after commit, including changes made by other API workers.
    await session.execute(text("SELECT pg_notify('openping_inbox_changes', :scope)"),
                          {"scope": json.dumps([conversation.waba_id, conversation.phone_number_id])})


async def project(session, key, *, incoming_at=None):
    conversation = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id)
                    .with_for_update().execution_options(populate_existing=True))).one()
    await session.refresh(key)
    if key.projected or key.expired:
        return
    conversation.next_seq += 1
    key.seq, key.projected = conversation.next_seq, True
    conversation.last_message_id = key.id
    conversation.last_activity_at = utcnow()
    if key.direction == "IN":
        conversation.unread_count += 1
        if incoming_at and (conversation.last_inbound_at is None or incoming_at > conversation.last_inbound_at):
            conversation.last_inbound_at = incoming_at
    session.add(key)
    await changed(session, conversation, "message", key.id)


async def enqueue(session, kind, reference, scope=""):
    await session.execute(insert(Job).values(id=stable("job", kind, reference), kind=kind,
        reference=reference, scope=scope, state="PENDING", attempts=0, due_at=utcnow()).on_conflict_do_nothing())


async def inbound(session, waba, number, value, message, received_at):
    kind = message.get("type", "unknown")
    if kind in MEDIA_TYPES | {"text", "button", "interactive", "location", "reaction", "system", "order"} and not isinstance(message.get(kind), dict):
        raise ValueError("Malformed message content")
    wamid = message.get("id")
    identity = message.get("from")
    if not isinstance(wamid, str) or not wamid or not isinstance(identity, str) or not identity:
        raise ValueError("Inbound message lacks id/from")
    # Opaque identifiers stay byte-for-byte; only a complete phone is a phone.
    phone = identity.lstrip("+") if re.fullmatch(r"\+?[0-9]{7,15}", identity) else None
    profile = next((c.get("profile", {}).get("name", "") for c in (value.get("contacts") if isinstance(value.get("contacts"), list) else [])
                    if isinstance(c, dict) and c.get("wa_id") == identity and isinstance(c.get("profile"), dict)), "")
    await lock(session, "message", waba, number, wamid)
    key = (await session.exec(select(MessageKey).where(MessageKey.waba_id == waba,
        MessageKey.phone_number_id == number, MessageKey.wamid == wamid))).first()
    if key and (key.projected or key.expired):
        return key
    if key is None:
        conversation = await conversation_for(session, waba, number, identity, str(profile), phone=phone)
        key = MessageKey(id=stable("inbound", waba, number, wamid), conversation_id=conversation.id,
                         waba_id=waba, phone_number_id=number, wamid=wamid, direction="IN",
                         created_at=received_at, provider_at=provider_time(message.get("timestamp"), received_at))
        session.add(key)
        await session.flush()
    # Do not resurrect expired data from an old archive replay.
    if key.created_at < retention_cutoff():
        key.expired = True
        session.add(key)
        return key
    kind = message.get("type", "unknown")
    payload = {"type": kind, "raw": message, "text": summary(message)}
    if kind in MEDIA_TYPES and isinstance(message.get(kind), dict) and message[kind].get("id"):
        meta = message[kind]
        asset_id = stable("asset", key.id)
        payload["asset_id"] = asset_id
        if not await session.get(MediaAsset, asset_id):
            session.add(MediaAsset(id=asset_id, waba_id=waba, phone_number_id=number, message_id=key.id,
                provider_id=str(meta["id"]), object_key=asset_id, mime=str(meta.get("mime_type", "")),
                kind=kind, filename=str(meta.get("filename", "attachment"))[:256],
                checksum=str(meta["sha256"]) if meta.get("sha256") else None))
            await enqueue(session, "media", asset_id, number)
    await storage.content(key, payload)
    await project(session, key, incoming_at=key.provider_at if kind not in {"system", "reaction", "unknown", "unsupported"} else None)
    if kind == "reaction":
        target = (await session.exec(select(MessageKey).where(MessageKey.waba_id == waba, MessageKey.phone_number_id == number,
            MessageKey.wamid == message["reaction"].get("message_id"), MessageKey.conversation_id == key.conversation_id))).first()
        if target and not target.expired:
            await storage.event(target, "", stable("reaction", key.id), {"kind": "reaction", "emoji": message["reaction"].get("emoji", ""), "sender": identity}, created_at=received_at)
            conversation = await session.get(Conversation, key.conversation_id)
            await changed(session, conversation, "reaction", target.id)
    return key


def summary(message):
    kind = message.get("type", "unknown")
    body = message.get(kind)
    if kind == "text" and isinstance(body, dict):
        return str(body.get("body", ""))
    if kind == "button" and isinstance(body, dict):
        return str(body.get("text", "Button response"))
    if kind == "interactive" and isinstance(body, dict):
        reply = body.get("button_reply") or body.get("list_reply") or body.get("nfm_reply") or {}
        return str(reply.get("title") or reply.get("body") or "Interactive response") if isinstance(reply, dict) else "Interactive response"
    if kind in MEDIA_TYPES and isinstance(body, dict):
        return str(body.get("caption") or body.get("filename") or kind.capitalize())
    if kind == "reaction" and isinstance(body, dict):
        return str(body.get("emoji") or "Reaction removed")
    if kind == "location" and isinstance(body, dict):
        return str(body.get("name") or f"Location: {body.get('latitude')}, {body.get('longitude')}")
    return {"contacts": "Contact card", "order": "Order", "system": "System update"}.get(kind, f"Unsupported message ({kind})")

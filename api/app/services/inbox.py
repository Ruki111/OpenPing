import json
import re
import calendar
from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import HTTPException
from jwt import InvalidTokenError
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import clickhouse
from app.core import inbox_pending as pending
from app.core.db import engine
from app.core.security import decode_access_token
from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.core.settings import settings
from app.repositories import inbox_storage as storage
from app.repositories import reports
from app.models.inbox import Conversation, MediaAsset, MessageKey
from app.repositories.inbox import InboxRepository
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_scope, get_connection, uses_environment


async def inbox_session():
    from app.core.db import engine
    from sqlmodel.ext.asyncio.session import AsyncSession
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session

MEDIA_TYPES = {"image", "audio", "video", "document", "sticker"}


def stable(*parts):
    return str(uuid5(NAMESPACE_URL, json.dumps(parts)))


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


async def contact_for(session, connection, phone, profile_name):
    actor = connection.connected_by if connection else None
    if uses_environment():
        actor = settings.inbox_contact_actor_id
    contact = await ContactService(ContactRepository(session)).get_or_create_by_phone(
        phone, profile_name or phone, actor)
    return contact.id if contact else None


async def conversation_for(session, waba, number, identity, profile_name="", *, phone=None):
    kind = "phone" if phone else "opaque"
    value = phone or identity
    if not value or len(value) > 256:
        raise ValueError("Missing or invalid sender identity")
    repo = InboxRepository(session)
    await repo.lock("identity", waba, number, kind, value)
    # The ID is derived from the identity, so it is the lookup.
    cid = stable("conversation", waba, number, kind, value)
    conversation = await repo.get_conversation(cid)
    connection = await get_connection(session)
    if conversation:
        if phone and conversation.contact_id is None:
            # First seen while linking was unavailable (e.g. no actor configured).
            conversation.contact_id = await contact_for(session, connection, phone, profile_name)
        return conversation
    contact_id = await contact_for(session, connection, phone, profile_name) if phone else None
    conversation = Conversation(id=cid, waba_id=waba, phone_number_id=number, contact_id=contact_id,
                                phone=phone, profile_name=profile_name[:256],
                                connection_id=connection.id if connection else None)
    repo.add(conversation)
    await repo.flush()
    return conversation


async def scoped_conversation(session, cid, *, for_update=False):
    waba, number, _ = await active_scope(session)
    conversation = await InboxRepository(session).find_scoped_conversation(cid, waba, number, for_update=for_update)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    return conversation


async def changed(session, conversation, kind, message_id=None):
    repo = InboxRepository(session)
    await repo.flush()
    set_committed_value(conversation, "revision", await repo.bump_revision(conversation.id))
    await repo.notify(conversation.waba_id, conversation.phone_number_id)


async def project(session, key, *, incoming_at=None):
    repo = InboxRepository(session)
    conversation = await repo.lock_conversation(key.conversation_id, reload=True)
    await repo.refresh(key)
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
    repo.add(key)
    await changed(session, conversation, "message", key.id)


async def inbound(session, waba, number, value, message, received_at):
    kind = message.get("type", "unknown")
    if kind in MEDIA_TYPES | {"text", "button", "interactive", "location", "reaction", "system", "order"} and not isinstance(message.get(kind), dict):
        raise ValueError("Malformed message content")
    wamid = message.get("id")
    identity = message.get("from")
    if not isinstance(wamid, str) or not wamid or not isinstance(identity, str) or not identity:
        raise ValueError("Inbound message lacks id/from")
    if kind == "unsupported" and (message.get("unsupported") or {}).get("type") == "poll_update":
        # Every tap on a poll comes as a message without the choice: noise, so not kept.
        return None
    # Opaque identifiers stay byte-for-byte; only a complete phone is a phone.
    phone = identity.lstrip("+") if re.fullmatch(r"\+?[0-9]{7,15}", identity) else None
    profile = next((c.get("profile", {}).get("name", "") for c in (value.get("contacts") if isinstance(value.get("contacts"), list) else [])
                    if isinstance(c, dict) and c.get("wa_id") == identity and isinstance(c.get("profile"), dict)), "")
    repo = InboxRepository(session)
    await repo.lock("message", waba, number, wamid)
    key = await repo.find_key(waba, number, wamid)
    if key and (key.projected or key.expired):
        return key
    if key is None:
        conversation = await conversation_for(session, waba, number, identity, str(profile), phone=phone)
        key = MessageKey(id=stable("inbound", waba, number, wamid), conversation_id=conversation.id,
                         waba_id=waba, phone_number_id=number, wamid=wamid, direction="IN",
                         created_at=received_at, provider_at=provider_time(message.get("timestamp"), received_at))
        repo.add(key)
        await repo.flush()
    # Do not resurrect expired data from an old archive replay.
    if key.created_at < retention_cutoff():
        key.expired = True
        repo.add(key)
        return key
    kind = message.get("type", "unknown")
    payload = {"type": kind, "raw": message, "text": summary(message)}
    if kind in MEDIA_TYPES and isinstance(message.get(kind), dict) and message[kind].get("id"):
        meta = message[kind]
        asset_id = stable("asset", key.id)
        payload["asset_id"] = asset_id
        if not await repo.get_asset(asset_id):
            repo.add(MediaAsset(id=asset_id, waba_id=waba, phone_number_id=number, message_id=key.id,
                provider_id=str(meta["id"]), object_key=asset_id, mime=str(meta.get("mime_type", "")),
                kind=kind, filename=str(meta.get("filename", "attachment"))[:256],
                checksum=str(meta["sha256"]) if meta.get("sha256") else None))
    await storage.content(key, payload)
    await project(session, key, incoming_at=key.provider_at if kind not in {"system", "reaction", "unknown", "unsupported"} else None)
    if kind == "reaction":
        target = await repo.find_key(waba, number, message["reaction"].get("message_id"),
                                     conversation_id=key.conversation_id)
        if target and not target.expired:
            await storage.event(target, stable("reaction", key.id), {"kind": "reaction", "emoji": message["reaction"].get("emoji", ""), "sender": identity}, created_at=received_at)
            conversation = await repo.get_conversation(key.conversation_id)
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
    if kind == "contacts" and isinstance(body, list) and body and isinstance(body[0], dict):
        name = body[0].get("name")
        name = name.get("formatted_name") if isinstance(name, dict) else None
        return f"Contact: {name}" if name else "Contact card"
    if kind == "unsupported":
        # Meta sends no content for these (polls, for one), only the type, on newer API versions.
        inner = body.get("type") if isinstance(body, dict) else None
        label = {"poll_creation": "Poll"}.get(inner) or "Message"
        return f"{label} (can't be shown here)"
    return {"contacts": "Contact card", "order": "Order", "system": "System update"}.get(kind, f"Unsupported message ({kind})")


def template_snapshot(stored: dict | None, components: list[dict], name: str) -> dict:
    """A sent template as the thread shows it: body as its text; header, footer and buttons beside."""
    from app.utils.message_payload import render_parts
    header, body, footer = render_parts(stored, components)
    buttons = [b["text"] for b in (stored or {}).get("buttons") or [] if b.get("text")]
    return {"type": "template", "text": body or name, "parts": {"header": header, "footer": footer, "buttons": buttons}}


def sent_snapshot(kind: str, content, stored_template: dict | None = None) -> dict:
    """What the thread shows for a message sent outside the inbox (an automation step)."""
    if kind == "template":
        return {**template_snapshot(stored_template, content.get("components") or [], content.get("name", "")),
                "raw": {"type": kind, kind: content}}
    snapshot = {"type": kind, "text": summary({"type": kind, kind: content}), "raw": {"type": kind, kind: content}}
    if kind == "interactive":
        header, action = content.get("header") or {}, content.get("action") or {}
        snapshot["text"] = (content.get("body") or {}).get("text", "")
        snapshot["parts"] = {
            "header": header.get("text", "") if header.get("type") == "text" else f"[{header['type']}]" if header else "",
            "footer": (content.get("footer") or {}).get("text", ""),
            "buttons": [b["reply"]["title"] for b in action.get("buttons", []) if "reply" in b]
                or [label for label in (action.get("button"), (action.get("parameters") or {}).get("display_text")) if label],
        }
    elif kind in MEDIA_TYPES:
        snapshot["text"] = content.get("caption", "")
    elif kind == "location":
        # Flow steps hold coordinates as text; the thread's map needs numbers, as Meta sends them.
        snapshot["raw"]["location"] = {**content, "latitude": float(content["latitude"]), "longitude": float(content["longitude"])}
    return snapshot


async def queue_sent(session, number, phone, mid, kind, content):
    """Put a message sent outside the inbox (an automation step) in the contact's thread before it
    goes to Meta. Returns the callback data to send with it, so even its first status finds it; None
    if the thread can't show it. Calling it again for the same mid reuses the message."""
    waba, active, _ = await active_scope(session)
    phone = phone.lstrip("+")
    if number != active or not re.fullmatch(r"[0-9]{7,15}", phone):
        return None
    repo = InboxRepository(session)
    key = await repo.get_key(mid)
    if key is None:
        stored = None
        if kind == "template":
            from app.repositories.templates import TemplateRepository
            stored = next((t.components for t in await TemplateRepository(session).approved(waba)
                           if t.name == content.get("name") and t.language == (content.get("language") or {}).get("code")), None)
        snapshot = sent_snapshot(kind, content, stored)
        if sent_media(kind, content)[0] and snapshot.get("parts"):
            snapshot["parts"]["header"] = ""  # the picture shows instead of "[image]"
        conversation = await conversation_for(session, waba, number, phone, phone=phone)
        key = MessageKey(id=mid, conversation_id=conversation.id, waba_id=waba, phone_number_id=number, direction="OUT")
        await storage.content(key, snapshot)
        await storage.event(key, stable("queued", mid), {"status": "QUEUED"})
        repo.add(key)
        await repo.flush()
        await project(session, key)
        # Before the commit, so a queued message is always one the abandoned-send sweep can settle.
        await pending.flow_sending(mid, key.created_at)
        await repo.commit()
    return f"inbox:v1:{key.conversation_id}:{key.id}"


async def settle_sent(session, mid, status, *, wamid=None, kind=None, content=None, error=None, response=None):
    """Record how a queue_sent message's send ended: ACCEPTED with its Meta ID, FAILED or UNKNOWN."""
    repo = InboxRepository(session)
    key = await repo.get_key(mid)
    if key is None or key.expired:
        await pending.flow_done(mid)
        return
    await storage.event(key, stable("outcome", mid), {"status": status, **({"response": response} if response else {}),
                                                      **({"error": error} if error else {})})
    if wamid:
        key.wamid = wamid  # an early status may already have set it, to the same ID
        repo.add(key)
    media_kind, media = sent_media(kind, content) if kind else (None, None)
    asset_id = stable("asset", mid)
    if media_kind and not await repo.get_asset(asset_id):
        # Fetched back from Meta by the download worker, like a received file.
        repo.add(MediaAsset(id=asset_id, waba_id=key.waba_id, phone_number_id=key.phone_number_id, message_id=key.id,
                            provider_id=str(media["id"]), object_key=asset_id, mime="", kind=media_kind,
                            filename=str(media.get("filename", "attachment"))[:256]))
    conversation = await repo.lock_conversation(key.conversation_id)
    await changed(session, conversation, "status", key.id)
    await repo.commit()
    await pending.flow_done(mid)


def sent_media(kind, content) -> tuple[str | None, dict | None]:
    """(kind, media object) of a sent message's file sent by Meta media ID: the message itself, or
    a header. Files sent by link have no ID to fetch, so they show as their caption only."""
    if kind == "interactive":
        kind, content = (content.get("header") or {}).get("type"), content.get("header") or {}
    elif kind == "template":
        header = next((c for c in content.get("components") or [] if c.get("type") == "header"), {})
        parameter = (header.get("parameters") or [{}])[0]
        kind, content = parameter.get("type"), parameter
    else:
        content = {kind: content}
    media = content.get(kind) if kind in MEDIA_TYPES else None
    return (kind, media) if isinstance(media, dict) and media.get("id") else (None, None)


def media_json(a):
    return {"id": a.id, "state": a.state, "kind": a.kind, "mime": a.mime, "filename": a.filename, "size": a.size}


async def hydrate(session, c, keys, actor=None):
    repo = InboxRepository(session)
    try:
        bodies = await storage.contents(c, [k.id for k in keys if not k.expired])
        # Errors are content too; retain only one summary per message in this bounded response.
        event_map, reactions = await storage.events(c, [k.id for k in keys])
        resent = await storage.resent(repo, c, [k.id for k in keys if k.direction == "OUT"])
    except Exception as error:
        raise HTTPException(503, "Message history is temporarily unavailable") from error
    # A reply's state is its strongest event; nothing about it stays in PostgreSQL.
    states = {k.id: storage.status(event_map.get(k.id)) for k in keys if k.direction == "OUT"}
    refs = {body.get("asset_id") for body in bodies.values() if body.get("asset_id")}
    assets = await repo.assets_for(c.waba_id, c.phone_number_id, [k.id for k in keys], refs) if keys else []
    media = {a.message_id: media_json(a) for a in assets}
    by_id = {a.id: a for a in assets}
    for mid, body in bodies.items():
        if body.get("asset_id") in by_id:
            media[mid] = media_json(by_id[body["asset_id"]])
    result = []
    for key in keys:
        content = bodies.get(key.id)
        event = event_map.get(key.id)
        if states.get(key.id) == "FAILED" and (why := storage.reason(event)):
            event = {**event, "error": why}
        quote = None
        quote_id = ((content or {}).get("raw", {}).get("context") or {}).get("id")
        if quote_id:
            quote = {"wamid": quote_id, "text": "Original message is unavailable"}
            original = await repo.find_key(c.waba_id, c.phone_number_id, quote_id, conversation_id=c.id, projected=True)
            if original and not original.expired:
                snapshot = (await storage.contents(c, [original.id])).get(original.id)
                if snapshot:
                    quote["text"] = snapshot.get("text", "Original message")
            elif actor:
                # A quoted broadcast: its send recorded the Meta ID and the text actually sent.
                try:
                    sent = await clickhouse.execute(
                        "SELECT broadcast_id, anyIf(text, text IS NOT NULL) AS text FROM message_events "
                        "WHERE message_id = {m:String} AND phone_number_id = {p:String} AND broadcast_id != '' "
                        "GROUP BY broadcast_id LIMIT 1 FORMAT JSONEachRow", params={"m": quote_id, "p": c.phone_number_id})
                except (httpx.HTTPError, RuntimeError):
                    sent = ""  # The thread still loads; the quote keeps the generic label.
                found = json.loads(sent) if sent.strip() else None
                broadcast = found and await repo.broadcast(found["broadcast_id"])
                if broadcast and broadcast.owner_id == actor and broadcast.waba_id == c.waba_id:
                    quote["text"] = f"Broadcast {broadcast.name}: {found['text']}" if found["text"] \
                        else f"Reply to broadcast: {broadcast.name}. Original sent text is unavailable."
        result.append({"id": key.id, "seq": key.seq, "direction": key.direction, "wamid": key.wamid,
            "created_at": key.created_at, "provider_at": key.provider_at,
            "content": content or {"type": "expired", "text": "Message content has expired or is unavailable"},
            "state": states.get(key.id), "event": event,
            "resent": key.id in resent, "resendable": bool(content and content.get("request")) and key.id not in resent
                and (states.get(key.id) == "UNKNOWN" or states.get(key.id) == "FAILED" and storage.resendable(event)), "reaction": reactions.get(key.id), "media": media.get(key.id), "quote": quote})
    return result


# ponytail: the newest broadcasts on this number, then the newest messages in them; widen both if
# threads need deeper broadcast history.
_BROADCAST_SCAN, _BROADCAST_MESSAGES = 200, 50
_BROADCAST_SENT = f"""
    SELECT broadcast_id, argMaxIf(text, event_ts, isNotNull(text)) AS sent_text,
           minIf(event_ts, isNotNull(text)) AS sent_at, max({clickhouse.STATE}) AS state
    FROM message_events
    WHERE broadcast_id IN {{ids:Array(String)}} AND contact_id = {{contact:String}}
    GROUP BY broadcast_id HAVING countIf(isNotNull(text)) > 0
    ORDER BY sent_at DESC LIMIT {_BROADCAST_MESSAGES}
    FORMAT JSONEachRow
"""


async def broadcast_messages(session, c, actor) -> list[dict]:
    """Broadcast templates sent to this conversation's contact, with the exact text sent. Only
    sends since the text was recorded have it. Like quoted replies, a campaign's name is shown to
    its owner only."""
    if c.contact_id is None:
        return []
    repo = InboxRepository(session)
    campaigns = {b_id: rest for b_id, *rest in await repo.recent_broadcasts(c.waba_id, c.phone_number_id, _BROADCAST_SCAN)}
    if not campaigns:
        return []
    try:
        rows = await clickhouse.execute(_BROADCAST_SENT, params={"ids": reports._ids(campaigns), "contact": c.contact_id})
    except (httpx.HTTPError, RuntimeError) as error:
        raise HTTPException(503, "Message history is temporarily unavailable") from error
    from app.utils.message_payload import MEDIA_FORMATS
    result, added = [], False
    for row in map(json.loads, rows.splitlines()):
        owner, name, media_id, filename, header_format, sample = campaigns[row["broadcast_id"]]
        state = clickhouse.STATES[row["state"]]
        text, media = row["sent_text"], None
        kind, media_id = MEDIA_FORMATS.get(header_format or ""), (media_id or "").strip()
        if kind and media_id:
            # One copy per campaign, fetched back from Meta by the download worker like a received file.
            asset_id = stable("asset", "broadcast", row["broadcast_id"])
            asset = await repo.get_asset(asset_id)
            if asset is None:
                asset = MediaAsset(id=asset_id, waba_id=c.waba_id, phone_number_id=c.phone_number_id, provider_id=media_id,
                                   object_key=asset_id, mime="", kind=kind,
                                   filename=(filename or "attachment")[:256])
                await repo.add_asset_once(asset)
                added = True
            media = media_json(asset)
        elif kind and (sample or "").startswith("https://"):
            # Sent with the template's own sample file, which Meta hosts at a public link.
            media = {"kind": kind, "url": sample, "filename": filename or kind, "state": "READY"}
        if media:
            text = text.removeprefix(f"[{kind}]").lstrip("\n")
        result.append({
            "broadcast_id": row["broadcast_id"],
            "name": name if owner == actor else None,
            "text": text,
            "media": media,
            "sent_at": row["sent_at"].replace(" ", "T") + "Z",
            "state": "UNKNOWN" if state == "IN_FLIGHT" else state,
        })
    if added:
        await repo.commit()
    return result


async def conversations_page(session, waba, number, q, unread, after, limit):
    """limit + 1 rows when there's another page."""
    return await InboxRepository(session).conversations_page(waba, number, q, unread, after, limit)


async def previews(waba, number, message_ids):
    return await storage.previews(waba, number, message_ids)


async def start_conversation(session, contact_id):
    contact = await ContactService(ContactRepository(session)).get(contact_id)
    if not contact or not contact.phone_digits:
        raise HTTPException(404, "Contact not found")
    if not settings.meta_sending_configured:
        raise HTTPException(409, "Connect WhatsApp first")
    waba, number, _ = await active_scope(session)
    c = await conversation_for(session, waba, number, contact.phone_digits, contact.name, phone=contact.phone_digits)
    await changed(session, c, "conversation")
    repo = InboxRepository(session)
    await repo.commit()
    await repo.refresh(c)
    return c


async def messages_page(session, cid, before_seq, limit):
    """(conversation, keys newest first, limit + 1 when there are older ones)."""
    c = await scoped_conversation(session, cid)
    return c, await InboxRepository(session).keys_page(cid, before_seq, limit)


async def mark_read(session, cid, through_seq):
    """(conversation, whether read_seq moved)."""
    c = await scoped_conversation(session, cid, for_update=True)
    through = min(through_seq, c.next_seq)
    if through <= c.read_seq:
        return c, False
    repo = InboxRepository(session)
    c.read_seq = through
    c.unread_count = await repo.count_unread_after(cid, through)
    await changed(session, c, "read")
    await repo.commit()
    await repo.refresh(c)
    return c, True


async def save_asset(session, asset):
    repo = InboxRepository(session)
    repo.add(asset)
    await repo.commit()


async def get_asset(session, asset_id):
    return await InboxRepository(session).get_asset(asset_id)


async def retry_download(session, asset_id):
    repo = InboxRepository(session)
    asset = await repo.lock_asset(asset_id)
    waba, number, _ = await active_scope(session)
    if not asset or (asset.waba_id, asset.phone_number_id) != (waba, number):
        raise HTTPException(404, "Attachment not found")
    if asset.state != "FAILED" or not asset.provider_id:
        raise HTTPException(409, "Only failed incoming downloads can be retried")
    asset.state, asset.attempts, asset.due_at = "PENDING", 0, utcnow()
    repo.add(asset)
    if asset.message_id:
        key = await repo.get_key(asset.message_id)
        c = await repo.lock_conversation(key.conversation_id)
        await changed(session, c, "media", key.id)
    await repo.commit()


async def authorized_scope(token):
    user_id, session_id = decode_access_token(token)
    async with AsyncSession(engine) as session:
        if not await UserRepository(session).get(user_id):
            raise InvalidTokenError("Account no longer exists")
        if not await SessionRepository(session).get(session_id, user_id):
            raise InvalidTokenError("Signed out")
        waba, number, _ = await active_scope(session)
        if not waba or not number:
            raise InvalidTokenError("WhatsApp is not connected")
        return waba, number

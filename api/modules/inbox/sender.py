"""Durable intents. Committed attempts are never repeated after uncertain outcomes."""
import hashlib
import json
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import OptOut
from modules.broadcasts.payload import MissingValue, build_components
from modules.contacts.model import Contact
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.inbox import storage
from modules.inbox.model import Conversation, MediaAsset, MessageKey, ProviderRoute, SendAttempt, SendIntent
from modules.inbox.service import active_scope, changed, lock, project, scoped_conversation, stable
from modules.templates.model import Template, utcnow
from modules.whatsapp import client as whatsapp

RANK = {"STAGING": 0, "QUEUED": 1, "IN_FLIGHT": 2, "UNKNOWN": 3, "ACCEPTED": 4, "SENT": 5, "FAILED": 6, "DELIVERED": 7, "READ": 8}


async def validate(session, conversation, body):
    kind = body["type"]
    waba, number, connection = await active_scope(session)
    configured = bool(connection and connection.access_token) or settings.meta_sending_configured
    if conversation.waba_id != waba or conversation.phone_number_id != number or not configured:
        raise HTTPException(409, "The original sender connection is unavailable")
    if not conversation.phone:
        raise HTTPException(409, "Replying to this phone-less identity is not yet supported")
    if (await session.exec(select(OptOut.id).where(OptOut.waba_id == conversation.waba_id, OptOut.phone == conversation.phone))).first():
        raise HTTPException(409, "This destination is suppressed. A customer inquiry does not remove an opt-out.")
    if kind != "template" and (conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - timedelta(hours=24)):
        raise HTTPException(409, "The 24-hour reply window is closed. Choose an approved template.")
    if kind == "template":
        template = (await session.exec(select(Template).where(Template.id == body.get("template_id")).execution_options(populate_existing=True))).first()
        if not template or template.waba_id != conversation.waba_id or template.status != "APPROVED":
            raise HTTPException(409, "Template is unavailable or no longer approved")
    if body.get("reply_to"):
        quote = await session.get(MessageKey, body["reply_to"])
        if not quote or quote.conversation_id != conversation.id or not quote.projected or quote.expired or not quote.wamid:
            raise HTTPException(422, "Quoted message is unavailable in this conversation")
    if kind in {"image", "audio", "video", "document", "sticker"}:
        if not settings.inbox_media_enabled:
            raise HTTPException(409, "Attachment sending is not enabled")
        asset = await session.get(MediaAsset, body.get("asset_id"))
        if not asset or asset.waba_id != conversation.waba_id or asset.phone_number_id != conversation.phone_number_id or asset.kind != kind or asset.state != "READY":
            raise HTTPException(422, "Attachment is not ready for this sender")
        if asset.message_id:
            owner = await session.get(MessageKey, asset.message_id)
            if owner and owner.conversation_id != conversation.id:
                raise HTTPException(422, "Attachment belongs to another conversation")
    if kind == "reaction":
        if not settings.inbox_reactions_enabled:
            raise HTTPException(409, "Reactions await verification for the pinned API version")
        quote = await session.get(MessageKey, body.get("reply_to"))
        if not quote or quote.provider_at is None or quote.provider_at <= utcnow() - timedelta(days=30):
            raise HTTPException(422, "Reaction target is unavailable or older than 30 days")


async def build_dispatch(session, conversation, body):
    kind = body["type"]
    payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": conversation.phone, "type": kind}
    if body.get("reply_to"):
        quote = await session.get(MessageKey, body["reply_to"])
        if kind == "reaction":
            payload["reaction"] = {"message_id": quote.wamid, "emoji": body.get("emoji", "")}
        else:
            payload["context"] = {"message_id": quote.wamid}
    if kind == "text":
        payload["text"] = {"body": body["text"], "preview_url": False}
    elif kind == "template":
        template = await session.get(Template, body["template_id"])
        contact = await session.get(Contact, conversation.contact_id) if conversation.contact_id else None
        try:
            components = build_components(template.components, body.get("variables") or {}, contact, {})
        except (MissingValue, AttributeError) as error:
            raise HTTPException(422, str(error)) from error
        payload["template"] = {"name": template.name, "language": {"code": template.language}, "components": components}
    elif kind != "reaction":
        # The provider ID is resolved at dispatch from the stable asset reference.
        payload[kind] = {"asset_id": body["asset_id"]}
        if body.get("text") and kind in {"image", "video", "document"}:
            payload[kind]["caption"] = body["text"]
    return payload


async def stage(session, cid, actor, request_key, body):
    if not request_key or len(request_key) > 200:
        raise HTTPException(422, "A nonempty Idempotency-Key of at most 200 characters is required")
    canonical = json.dumps({"conversation": cid, "body": body}, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    await lock(session, "request", actor, request_key)
    existing = (await session.exec(select(SendIntent).where(SendIntent.sent_by == actor, SendIntent.request_key == request_key))).first()
    conversation = await scoped_conversation(session, cid)
    if existing:
        if existing.payload_hash != digest:
            raise HTTPException(409, "Idempotency-Key already used with a different request")
        key = await session.get(MessageKey, existing.message_id)
        if existing.state != "STAGING":
            return key, existing
    else:
        if not settings.inbox_replies_enabled:
            raise HTTPException(409, "Replies are not enabled for this deployment")
        await validate(session, conversation, body)
        await build_dispatch(session, conversation, body)  # reject bad template values before reserving
        if body.get("resend_of"):
            previous = await session.get(MessageKey, body["resend_of"])
            intent = (await session.exec(select(SendIntent).where(SendIntent.message_id == body["resend_of"]))).first()
            if not previous or previous.conversation_id != cid or not intent or intent.state != "UNKNOWN" or not body.get("confirm_duplicate_risk"):
                raise HTTPException(409, "An unknown resend requires explicit duplicate-risk confirmation")
        key = MessageKey(conversation_id=cid, waba_id=conversation.waba_id, phone_number_id=conversation.phone_number_id, direction="OUT")
        session.add(key)
        await session.flush()
        existing = SendIntent(message_id=key.id, sent_by=actor, request_key=request_key, payload_hash=digest)
        session.add(existing)
        await session.commit()
    # Resumable STAGING: the same key/body can safely repeat this insert.
    await lock(session, "send-message", key.id)
    await session.refresh(existing)
    if existing.state != "STAGING":
        return key, existing
    try:
        await validate(session, conversation, body)
        dispatch = await build_dispatch(session, conversation, body)
    except HTTPException:
        # Definite rejection before content or send: a STAGING row here would block
        # the conversation FIFO forever, since stage repair cannot invent content.
        existing.state = "FAILED"
        session.add(existing)
        await session.commit()
        raise
    display_text = body.get("text", "")
    if body["type"] == "template":
        template = await session.get(Template, body["template_id"])
        display_text = (template.components.get("body") or {}).get("text") or template.name
        body_component = next((c for c in dispatch["template"].get("components", []) if c.get("type") == "body"), {})
        for index, parameter in enumerate(body_component.get("parameters", []), 1):
            name = parameter.get("parameter_name") or str(index)
            display_text = display_text.replace("{{" + name + "}}", str(parameter.get("text", "")))
    snapshot = {"type": body["type"], "text": display_text,
                "request": body, "dispatch": dispatch, "reply_to": body.get("reply_to"), "asset_id": body.get("asset_id")}
    await storage.content(key, snapshot)
    await project(session, key)
    existing.state = "QUEUED"
    session.add(existing)
    if body.get("asset_id"):
        asset = await session.get(MediaAsset, body["asset_id"])
        if asset.message_id is None:
            asset.message_id = key.id
        # Reusing an attachment retains it for the new message's own horizon.
        asset.created_at = max(asset.created_at, key.created_at)
        session.add(asset)
    await session.commit()
    return key, existing


async def route(session, key, attempt_id, wamid):
    await session.execute(insert(ProviderRoute).values(id=stable("route", key.waba_id, key.phone_number_id, wamid),
        waba_id=key.waba_id, phone_number_id=key.phone_number_id, wamid=wamid,
        message_id=key.id, attempt_id=attempt_id, created_at=utcnow()).on_conflict_do_nothing())
    existing = (await session.exec(select(ProviderRoute).where(ProviderRoute.waba_id == key.waba_id,
        ProviderRoute.phone_number_id == key.phone_number_id, ProviderRoute.wamid == wamid))).one()
    if existing.message_id != key.id or existing.attempt_id != attempt_id:
        raise ValueError("Provider identifier conflicts with a different attempt")
    attempt = await session.get(SendAttempt, attempt_id)
    if attempt.wamid and attempt.wamid != wamid:
        raise ValueError("Attempt already has a different provider identifier")
    intent = await session.get(SendIntent, attempt.intent_id)
    if key.wamid is None or intent.attempt_id == attempt_id:
        key.wamid = wamid
    session.add(key)


async def apply_status(session, waba, number, item, received_at):
    callback = str(item.get("biz_opaque_callback_data", ""))
    key, attempt = None, None
    if callback.startswith("inbox:v1:"):
        parts = callback.split(":")
        if len(parts) != 5:
            raise ValueError("Invalid inbox callback")
        _, _, cid, mid, aid = parts
        key, attempt = await session.get(MessageKey, mid), await session.get(SendAttempt, aid)
        if not key or not attempt:
            raise ValueError("Unknown inbox callback")
        intent = await session.get(SendIntent, attempt.intent_id)
        if key.conversation_id != cid or intent.message_id != mid or key.waba_id != waba or key.phone_number_id != number:
            raise ValueError("Foreign inbox callback")
    else:
        found = (await session.exec(select(ProviderRoute).where(ProviderRoute.waba_id == waba,
            ProviderRoute.phone_number_id == number, ProviderRoute.wamid == str(item.get("id", ""))))).first()
        if found and found.message_id and found.attempt_id:
            key, attempt = await session.get(MessageKey, found.message_id), await session.get(SendAttempt, found.attempt_id)
    if not key or not attempt:
        return False
    if key.expired:
        return True
    await lock(session, "send-message", key.id)
    await session.refresh(attempt)
    intent = await session.get(SendIntent, attempt.intent_id)
    await session.refresh(intent)
    wamid = item.get("id")
    if not isinstance(wamid, str) or not wamid:
        raise ValueError("Status lacks provider identifier")
    conversation = await session.get(Conversation, key.conversation_id)
    if item.get("recipient_id") and str(item["recipient_id"]) != conversation.phone:
        raise ValueError("Status recipient does not match its conversation")
    await route(session, key, attempt.id, wamid)
    attempt.wamid = wamid
    state = str(item.get("status", "")).upper()
    event_id = stable("status", waba, number, json.dumps(item, sort_keys=True))
    await storage.event(key, attempt.id, event_id, item, created_at=received_at)
    if state in {"SENT", "FAILED", "DELIVERED", "READ"} and RANK[state] > RANK.get(attempt.state, 0):
        attempt.state = state
        if intent.attempt_id == attempt.id or state in {"DELIVERED", "READ"}:
            intent.state = state
        session.add(attempt)
        session.add(intent)
        conversation = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
        await changed(session, conversation, "status", key.id)
    return True


async def index_broadcast_status(session, waba, number, item, rows):
    for row in rows:
        if row["broadcast_id"] and row.get("message_id"):
            await session.execute(insert(ProviderRoute).values(id=stable("route", waba, number, row["message_id"]),
                waba_id=waba, phone_number_id=number, wamid=row["message_id"], broadcast_id=row["broadcast_id"],
                contact_id=row["contact_id"], created_at=utcnow()).on_conflict_do_nothing())


async def dispatch(intent_id, *, client=None):
    """Caller owns the number's sender turn. At most one automatic HTTP call."""
    async with AsyncSession(engine, expire_on_commit=False) as session:
        intent = await session.get(SendIntent, intent_id)
        if intent is None:
            return True
        key = await session.get(MessageKey, intent.message_id)
        await lock(session, "send-message", key.id)
        await session.refresh(intent)
        conversation = await session.get(Conversation, key.conversation_id)
        if intent.state == "IN_FLIGHT":
            attempt = await session.get(SendAttempt, intent.attempt_id)
            # This is a recovered committed attempt, never a reason to send again.
            if attempt.state == "IN_FLIGHT":
                attempt.state, intent.state = "UNKNOWN", "UNKNOWN"
                await storage.event(key, attempt.id, stable("recovery", attempt.id), {"status": "UNKNOWN", "error": "Interrupted attempt; Meta may have received it. Automatic retry is disabled."})
                session.add(attempt)
                session.add(intent)
                conversation = (await session.exec(select(Conversation).where(Conversation.id == conversation.id).with_for_update())).one()
                await changed(session, conversation, "status", key.id)
                await session.commit()
            return True
        if intent.state != "QUEUED" or intent.due_at > utcnow():
            return intent.state != "QUEUED"
        from sqlalchemy.orm import aliased
        older, older_key = aliased(SendIntent), aliased(MessageKey)
        predecessor = (await session.exec(select(older.id).join(older_key, older_key.id == older.message_id).where(
            older_key.conversation_id == key.conversation_id, older.state.in_(["STAGING", "QUEUED", "IN_FLIGHT"]),
            older.created_at < intent.created_at).limit(1))).first()
        if predecessor:
            # Step aside so the number's other conversations aren't held behind this one.
            intent.due_at = utcnow() + timedelta(seconds=1)
            session.add(intent)
            await session.commit()
            return False
        content = (await storage.contents(conversation, [key.id])).get(key.id)
        if not content:
            raise RuntimeError("Dispatch content is unavailable")
        try:
            await validate(session, conversation, content["request"])
            if content["type"] == "template":
                # Do not silently send an edited template in place of the staged snapshot.
                current = await build_dispatch(session, conversation, content["request"])
                if current != content["dispatch"]:
                    raise HTTPException(409, "Template changed after this reply was queued")
        except HTTPException as error:
            await storage.event(key, "", stable("local-failure", key.id), {"status": "FAILED", "error": error.detail})
            intent.state = "FAILED"
            session.add(intent)
            conversation = (await session.exec(select(Conversation).where(Conversation.id == conversation.id).with_for_update())).one()
            await changed(session, conversation, "status", key.id)
            await session.commit()
            return True
        business_initiated = content["type"] == "template" and (conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - timedelta(hours=24))
        if business_initiated:
            from modules.broadcasts import allowance
            room = await allowance.check(key.phone_number_id, 1)
            if room.status in {"wait", "over"}:
                intent.due_at = utcnow() + timedelta(hours=1)
                session.add(intent)
                await session.commit()
                return False
        _, _, connection = await active_scope(session)
        from modules.whatsapp.connection import uses_environment
        token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
        payload = dict(content["dispatch"])
        if content.get("asset_id"):
            from modules.inbox.media import provider_upload
            asset = await session.get(MediaAsset, content["asset_id"])
            provider_id = await provider_upload(asset, client=client, access_token=token)
            payload[content["type"]] = {k: v for k, v in payload[content["type"]].items() if k != "asset_id"}
            payload[content["type"]]["id"] = provider_id
        from modules.broadcasts.pacing import pace
        speed = await pace(key.phone_number_id)
        await speed.limiter.acquire()
        # Budget/throttle waits can outlive admission permission.
        await session.refresh(conversation)
        try:
            await validate(session, conversation, content["request"])
        except HTTPException as error:
            await storage.event(key, "", stable("local-failure", key.id), {"status": "FAILED", "error": error.detail})
            intent.state = "FAILED"
            session.add(intent)
            await changed(session, conversation, "status", key.id)
            await session.commit()
            return True
        attempt = SendAttempt(intent_id=intent.id)
        session.add(attempt)
        await session.flush()
        intent.attempt_id, intent.state = attempt.id, "IN_FLIGHT"
        session.add(intent)
        conversation = (await session.exec(select(Conversation).where(Conversation.id == conversation.id).with_for_update())).one()
        await changed(session, conversation, "status", key.id)
        payload["biz_opaque_callback_data"] = f"inbox:v1:{conversation.id}:{key.id}:{attempt.id}"
        await session.commit()  # Before the external call, including its callback route.
        aid, mid = attempt.id, key.id
    state, response, retry_eligible, number_throttle = "UNKNOWN", {}, False, False
    try:
        response = await whatsapp.send_message(payload, phone_number_id=key.phone_number_id, client=client, access_token=token)
        messages = response.get("messages")
        wamid = messages[0].get("id") if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
        state = "ACCEPTED" if isinstance(wamid, str) and wamid else "UNKNOWN"
    except whatsapp.MetaApiError as error:
        response = {"error": error.payload, "http_status": error.status_code}
        state = "FAILED" if 400 <= error.status_code < 500 and error.status_code != 408 and error.code is not None else "UNKNOWN"
        # Only an explicit provider rejection can be automatically tried again.
        retry_eligible = state == "FAILED" and error.code in {4, 80007, 130429, 131056, 131057, 133016}
        number_throttle = retry_eligible and error.code != 131056
    except Exception as error:
        response = {"error": type(error).__name__}
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await lock(session, "send-message", mid)
        key = await session.get(MessageKey, mid)
        attempt = await session.get(SendAttempt, aid)
        intent = await session.get(SendIntent, attempt.intent_id)
        await storage.event(key, aid, stable("outcome", aid), {"status": state, "response": response})
        if state == "ACCEPTED" and business_initiated:
            from modules.analytics import clickhouse
            conversation = await session.get(Conversation, key.conversation_id)
            await clickhouse.insert("inbox_template_usage", [{"message_id": key.id, "waba_id": key.waba_id,
                "phone_number_id": key.phone_number_id, "contact_id": conversation.contact_id,
                "destination": conversation.phone, "created_at": attempt.started_at}])
        if state == "ACCEPTED":
            await route(session, key, aid, wamid)
            attempt.wamid = wamid
        if RANK[state] > RANK[attempt.state]:
            attempt.state = state
        attempt.finished_at = utcnow()
        intent.state = attempt.state
        if retry_eligible and attempt.state == "FAILED":
            from sqlalchemy import func
            count = (await session.exec(select(func.count()).select_from(SendAttempt).where(SendAttempt.intent_id == intent.id))).one()
            if count < 5:
                intent.state, intent.due_at = "QUEUED", utcnow() + timedelta(seconds=min(120, 2 ** count * 5))
        session.add(attempt)
        session.add(intent)
        conversation = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
        await changed(session, conversation, "status", key.id)
        await session.commit()
    if number_throttle and intent.state == "QUEUED":
        from modules.inbox.coordinator import block
        await block(key.phone_number_id, intent.due_at)
    return intent.state != "QUEUED"


async def service_interactive(number, *, limit=4):
    """Called with the sender turn held: the due replies on this number, oldest first. Returns
    how many finished."""
    if not settings.inbox_replies_enabled:
        return 0
    async with AsyncSession(engine) as session:
        rows = (await session.exec(select(SendIntent.id).join(MessageKey, MessageKey.id == SendIntent.message_id)
            .where(MessageKey.phone_number_id == number, SendIntent.state.in_(["QUEUED", "IN_FLIGHT"]),
                   SendIntent.due_at <= utcnow()).order_by(SendIntent.created_at, SendIntent.id).limit(limit))).all()
    done = 0
    async with httpx.AsyncClient(timeout=30) as client:
        for intent_id in rows:
            try:
                done += await dispatch(intent_id, client=client)
            except Exception as error:
                await deferred(intent_id, error)
    return done


async def deferred(intent_id, error):
    """A dispatch raised. A preparation rejection has no provider attempt and fails; a recording
    error after an attempt stays UNKNOWN, never resendable. Anything else is tried again later."""
    import logging
    permanent = isinstance(error, ValueError) or (isinstance(error, whatsapp.MetaApiError) and error.status_code in {400, 404, 410})
    logging.getLogger(__name__).warning("Dispatch of intent %s failed (%s), permanent=%s", intent_id, type(error).__name__, permanent)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        intent = await session.get(SendIntent, intent_id)
        key = await session.get(MessageKey, intent.message_id)
        await lock(session, "send-message", key.id)
        await session.refresh(intent)
        if intent.state not in {"QUEUED", "IN_FLIGHT"}:
            return
        if permanent:
            intent.state = "UNKNOWN" if intent.attempt_id else "FAILED"
            await storage.event(key, intent.attempt_id or "", stable("dispatch-failure", intent.id),
                {"status": intent.state, "error": "Attachment preparation or send bookkeeping failed: " + type(error).__name__})
            c = (await session.exec(select(Conversation).where(Conversation.id == key.conversation_id).with_for_update())).one()
            await changed(session, c, "status", key.id)
        else:
            # ponytail: fixed delay; an interrupted IN_FLIGHT attempt becomes UNKNOWN on the next try.
            intent.due_at = utcnow() + timedelta(seconds=30)
        session.add(intent)
        await session.commit()

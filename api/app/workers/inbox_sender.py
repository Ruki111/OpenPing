"""Inbox replies: staged into the number's Redis waiting list, sent by the number's RabbitMQ consumer
at most once each. Every state (queued, sending, Meta's outcome and statuses) is a ClickHouse event."""
import json
import logging
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlmodel.ext.asyncio.session import AsyncSession

from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.core.db import engine
from app.core.settings import settings
from app.core import inbox_pending as pending
from app.repositories import inbox_storage as storage
from app.utils import allowance
from app.core import queue as send_queue
from app.core.coordinator import sender_turn
from app.utils.pacing import pace
from app.utils.message_payload import MissingValue, build_components
from app.services.messages import MessageService
from app.models.inbox import MessageKey
from app.repositories.inbox import InboxRepository
from app.services.inbox import active_scope, changed, project, scoped_conversation, stable, template_snapshot
from app.models.templates import utcnow
from app.repositories.templates import TemplateRepository
from app.services.templates import TemplateService, with_sample_media
from app.core import whatsapp_client as whatsapp
from app.core.whatsapp_connection import uses_environment

logger = logging.getLogger(__name__)


class Retry(Exception):
    """Not sent, and not the reply's fault (a dependency was down): try again later."""


async def validate(session, conversation, body):
    kind = body["type"]
    repo = InboxRepository(session)
    contacts = ContactService(ContactRepository(session))
    waba, number, connection = await active_scope(session)
    configured = bool(connection and connection.access_token) or settings.meta_sending_configured
    if conversation.waba_id != waba or conversation.phone_number_id != number or not configured:
        raise HTTPException(409, "The original sender connection is unavailable")
    if not conversation.phone:
        raise HTTPException(409, "Replying to this phone-less identity is not yet supported")
    if await contacts.is_suppressed(conversation.waba_id, conversation.phone):
        raise HTTPException(409, "This destination is suppressed. A customer inquiry does not remove an opt-out.")
    if kind != "template" and (conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - timedelta(hours=24)):
        raise HTTPException(409, "The 24-hour reply window is closed. Choose an approved template.")
    if kind == "template":
        template = await TemplateService(TemplateRepository(session)).get(body.get("template_id"), fresh=True)
        if not template or template.waba_id != conversation.waba_id or template.status != "APPROVED":
            raise HTTPException(409, "Template is unavailable or no longer approved")
        if template.category == "MARKETING" and await contacts.marketing_stopped(conversation.waba_id, conversation.phone):
            raise HTTPException(409, "This person stopped marketing messages from you in WhatsApp. Choose a utility template.")
    if body.get("reply_to"):
        quote = await repo.get_key(body["reply_to"])
        if not quote or quote.conversation_id != conversation.id or not quote.projected or quote.expired or not quote.wamid:
            raise HTTPException(422, "Quoted message is unavailable in this conversation")
    if kind in {"image", "audio", "video", "document", "sticker"}:
        if not settings.inbox_media_enabled:
            raise HTTPException(409, "Attachment sending is not enabled")
        asset = await repo.get_asset(body.get("asset_id"))
        if not asset or asset.waba_id != conversation.waba_id or asset.phone_number_id != conversation.phone_number_id or asset.kind != kind or asset.state != "READY":
            raise HTTPException(422, "Attachment is not ready for this sender")
        if asset.message_id:
            owner = await repo.get_key(asset.message_id)
            if owner and owner.conversation_id != conversation.id:
                raise HTTPException(422, "Attachment belongs to another conversation")
    if kind == "reaction":
        if not settings.inbox_reactions_enabled:
            raise HTTPException(409, "Reactions await verification for the pinned API version")
        quote = await repo.get_key(body.get("reply_to"))
        if not quote or quote.provider_at is None or quote.provider_at <= utcnow() - timedelta(days=30):
            raise HTTPException(422, "Reaction target is unavailable or older than 30 days")


async def build_dispatch(session, conversation, body):
    kind = body["type"]
    payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": conversation.phone, "type": kind}
    if body.get("reply_to"):
        quote = await InboxRepository(session).get_key(body["reply_to"])
        if kind == "reaction":
            payload["reaction"] = {"message_id": quote.wamid, "emoji": body.get("emoji", "")}
        else:
            payload["context"] = {"message_id": quote.wamid}
    if kind == "text":
        payload["text"] = {"body": body["text"], "preview_url": False}
    elif kind == "template":
        template = await TemplateService(TemplateRepository(session)).get(body["template_id"])
        contact = await ContactService(ContactRepository(session)).get(conversation.contact_id) if conversation.contact_id else None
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


async def stage(session, cid, actor, body):
    """Store the reply and add it to the number's waiting list. Returns its message key."""
    if not settings.inbox_replies_enabled:
        raise HTTPException(409, "Replies are not enabled for this deployment")
    repo = InboxRepository(session)
    conversation = await scoped_conversation(session, cid)
    await validate(session, conversation, body)
    if body["type"] == "template":
        template = await TemplateService(TemplateRepository(session)).get(body["template_id"])
        try:
            # Resolved once here, so the stored request rebuilds to the same dispatch later.
            body = {**body, "variables": await with_sample_media(template, body.get("variables"), conversation.phone_number_id)}
        except MissingValue as error:
            raise HTTPException(422, str(error)) from error
    dispatch = await build_dispatch(session, conversation, body)  # reject bad template values before storing
    if body.get("resend_of"):
        # Held to commit, so two tabs can't both resend the same reply.
        await repo.lock_conversation(cid)
        if await storage.resent(repo, conversation, [body["resend_of"]]):
            raise HTTPException(409, "This reply was already sent again")
        previous = await repo.get_key(body["resend_of"])
        latest = previous and previous.conversation_id == cid and (await storage.events(conversation, [previous.id]))[0].get(previous.id)
        state = latest and storage.status(latest)
        if state == "FAILED" and not storage.resendable(latest):
            raise HTTPException(409, "This reply would fail again. Check the reason under it.")
        if state != "FAILED" and (state != "UNKNOWN" or not body.get("confirm_duplicate_risk")):
            raise HTTPException(409, "An unknown resend requires explicit duplicate-risk confirmation")
    key = MessageKey(conversation_id=cid, waba_id=conversation.waba_id, phone_number_id=conversation.phone_number_id, direction="OUT")
    shown = {"type": body["type"], "text": body.get("text", "")}
    if body["type"] == "template":
        template = await TemplateService(TemplateRepository(session)).get(body["template_id"])
        shown = template_snapshot(template.components, dispatch["template"].get("components", []), template.name)
    snapshot = {**shown, "sent_by": actor,
                "request": body, "dispatch": dispatch, "reply_to": body.get("reply_to"), "asset_id": body.get("asset_id")}
    # Content and the QUEUED state are stored before the key commits, so a visible reply has both.
    await storage.content(key, snapshot)
    await storage.event(key, stable("queued", key.id), {"status": "QUEUED"})
    repo.add(key)
    await repo.flush()
    await project(session, key)
    if body.get("asset_id"):
        asset = await repo.get_asset(body["asset_id"])
        if asset.message_id is None:
            asset.message_id = key.id
        # Reusing an attachment retains it for the new message's own horizon.
        asset.created_at = max(asset.created_at, key.created_at)
        repo.add(asset)
    await repo.commit()
    try:
        await pending.add(key.phone_number_id, key.id)
    except pending.RedisError as error:
        await fail(session, key, "The reply could not be queued. Send it again.")
        raise RuntimeError("Reply waiting list unavailable") from error
    await send_queue.publish_replies(key.phone_number_id)
    return key


async def fail(session, key, reason):
    """Record a reply that will never be sent, with the reason the thread shows."""
    await storage.event(key, stable("local-failure", key.id), {"status": "FAILED", "error": reason})
    repo = InboxRepository(session)
    conversation = await repo.lock_conversation(key.conversation_id)
    await changed(session, conversation, "status", key.id)
    await repo.commit()


async def route(session, key, wamid):
    """Bind the reply to its Meta ID; the scoped unique key stops two messages sharing one."""
    if key.wamid and key.wamid != wamid:
        raise ValueError("Provider identifier conflicts with a different message")
    key.wamid = wamid
    InboxRepository(session).add(key)


async def apply_status(session, waba, number, item, received_at):
    callback = str(item.get("biz_opaque_callback_data", ""))
    repo = InboxRepository(session)
    key = None
    if callback.startswith("inbox:v1:"):
        parts = callback.split(":")
        # Replies sent before attempts were dropped carry a fifth, ignored part.
        if len(parts) not in {4, 5}:
            raise ValueError("Invalid inbox callback")
        cid, mid = parts[2], parts[3]
        key = await repo.get_key(mid)
        if not key:
            raise ValueError("Unknown inbox callback")
        if key.conversation_id != cid or key.waba_id != waba or key.phone_number_id != number:
            raise ValueError("Foreign inbox callback")
    else:
        # No callback data: match the reply by the Meta ID its acceptance stored.
        key = await repo.find_key(waba, number, str(item.get("id", "")), direction="OUT")
    if not key or key.direction != "OUT":
        return False
    if key.expired:
        return True
    wamid = item.get("id")
    if not isinstance(wamid, str) or not wamid:
        raise ValueError("Status lacks provider identifier")
    conversation = await repo.get_conversation(key.conversation_id)
    if item.get("recipient_id") and str(item["recipient_id"]) != conversation.phone:
        raise ValueError("Status recipient does not match its conversation")
    await route(session, key, wamid)
    state = str(item.get("status", "")).upper()
    event_id = stable("status", waba, number, json.dumps(item, sort_keys=True))
    await storage.event(key, event_id, item, created_at=received_at)
    if state in {"SENT", "FAILED", "DELIVERED", "READ"}:
        conversation = await repo.lock_conversation(key.conversation_id)
        await changed(session, conversation, "status", key.id)
    return True


async def send_replies(number):
    """A RabbitMQ reply job: send the number's waiting replies under its sender turn. A busy turn
    leaves them waiting; broadcast slices send waiting replies first."""
    async with sender_turn(number) as held:
        if held:
            await drain(number)


async def drain(number):
    """Caller holds the number's sender turn. Sends waiting replies, oldest first; returns how many."""
    if not settings.inbox_replies_enabled:
        return 0
    # Only the turn's holder sends, so a reply already marked sending was interrupted mid-call.
    for mid in await pending.interrupted(number):
        await settle_interrupted(mid)
        await pending.done(number, mid)
    sent = 0
    async with httpx.AsyncClient(timeout=30) as client:
        while mid := await pending.take(number):
            try:
                await send(mid, client=client)
            except Retry as error:
                logger.warning("Reply %s not sent yet (%s); it stays waiting", mid, error.__cause__ or error)
                await pending.put_back(number, mid)
                break
            except Exception:
                # After the Meta call: the outcome wasn't recorded. The next drain marks it UNKNOWN.
                logger.exception("Recording reply %s failed", mid)
                break
            await pending.done(number, mid)
            sent += 1
    return sent


async def settle_interrupted(mid):
    async with AsyncSession(engine, expire_on_commit=False) as session:
        repo = InboxRepository(session)
        key = await repo.get_key(mid)
        if key and not key.expired:
            await storage.event(key, stable("recovery", key.id), {"status": "UNKNOWN", "error": "Interrupted send; Meta may have received it."})
            conversation = await repo.lock_conversation(key.conversation_id)
            await changed(session, conversation, "status", key.id)
            await repo.commit()


async def send(mid, *, client=None):
    """One reply, one Meta call at most. Raises Retry if it wasn't sent and can be tried again."""
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            repo = InboxRepository(session)
            key = await repo.get_key(mid)
            if key is None or key.expired:
                return
            conversation = await repo.get_conversation(key.conversation_id)
            prepared = await prepare(session, key, conversation, client)
    except Exception as error:
        # Nothing reached Meta yet.
        raise Retry() from error
    if prepared is None:
        return
    payload, token, business_initiated = prepared
    sent_at = utcnow()
    state, response, reason = "UNKNOWN", {}, None
    try:
        response = await MessageService().send(payload, phone_number_id=key.phone_number_id, client=client, access_token=token)
        messages = response.get("messages")
        wamid = messages[0].get("id") if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
        state = "ACCEPTED" if isinstance(wamid, str) and wamid else "UNKNOWN"
    except whatsapp.MetaApiError as error:
        response, reason = {"error": error.payload, "http_status": error.status_code}, error.message
        state = "FAILED" if 400 <= error.status_code < 500 and error.status_code != 408 and error.code is not None else "UNKNOWN"
    except Exception as error:
        response = {"error": type(error).__name__}
    async with AsyncSession(engine, expire_on_commit=False) as session:
        repo = InboxRepository(session)
        key = await repo.get_key(mid)
        # A top-level error is what the thread shows under a failed reply.
        await storage.event(key, stable("outcome", key.id), {"status": state, "response": response, **({"error": reason} if reason else {})})
        if state == "ACCEPTED" and business_initiated:
            from app.core import clickhouse
            conversation = await repo.get_conversation(key.conversation_id)
            await clickhouse.insert("inbox_template_usage", [{"message_id": key.id, "waba_id": key.waba_id,
                "phone_number_id": key.phone_number_id, "contact_id": conversation.contact_id,
                "destination": conversation.phone, "created_at": sent_at}])
        if state == "ACCEPTED":
            await route(session, key, wamid)
        conversation = await repo.lock_conversation(key.conversation_id)
        await changed(session, conversation, "status", key.id)
        await repo.commit()


async def prepare(session, key, conversation, client):
    """Recheck the reply and build its Meta request; None if it failed (recorded) instead."""
    content = (await storage.contents(conversation, [key.id])).get(key.id)
    if not content:
        await fail(session, key, "The reply's content is unavailable")
        return None
    try:
        await validate(session, conversation, content["request"])
        if content["type"] == "template":
            # Do not silently send an edited template in place of the staged snapshot.
            current = await build_dispatch(session, conversation, content["request"])
            if current != content["dispatch"]:
                raise HTTPException(409, "Template changed after this reply was queued")
    except HTTPException as error:
        await fail(session, key, error.detail)
        return None
    business_initiated = content["type"] == "template" and (conversation.last_inbound_at is None or conversation.last_inbound_at <= utcnow() - timedelta(hours=24))
    if business_initiated:
        room = await allowance.check(key.phone_number_id, 1)
        if room.status in {"wait", "over"}:
            await fail(session, key, "The number's daily limit for business-initiated messages is reached. Send it again later.")
            return None
    repo = InboxRepository(session)
    _, _, connection = await active_scope(session)
    token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
    payload = dict(content["dispatch"])
    if content.get("asset_id"):
        from app.utils.inbox_media import provider_upload
        asset = await repo.get_asset(content["asset_id"])
        try:
            provider_id = await provider_upload(asset, client=client, access_token=token)
        except (ValueError, whatsapp.MetaApiError) as error:
            if isinstance(error, whatsapp.MetaApiError) and error.retryable:
                raise
            await fail(session, key, "The attachment could not be prepared for sending")
            return None
        payload[content["type"]] = {k: v for k, v in payload[content["type"]].items() if k != "asset_id"}
        payload[content["type"]]["id"] = provider_id
    speed = await pace(key.phone_number_id)
    await speed.limiter.acquire()
    # Pacing waits can outlive admission permission.
    await repo.refresh(conversation)
    try:
        await validate(session, conversation, content["request"])
    except HTTPException as error:
        await fail(session, key, error.detail)
        return None
    await storage.event(key, stable("sending", key.id), {"status": "IN_FLIGHT"})
    conversation = await repo.lock_conversation(conversation.id)
    await changed(session, conversation, "status", key.id)
    await repo.commit()
    payload["biz_opaque_callback_data"] = f"inbox:v1:{conversation.id}:{key.id}"
    return payload, token, business_initiated

"""Sends one message step (text, media, location or contact cards) to the contact.

Errors decide what Temporal does next: if the SDK marks the request retryable (never reached
Meta, 429, 5xx, a transient Meta code) it is retried; if Meta refused it, or it may have arrived
but no answer came back, it is not retried, so a contact never gets the same message twice, and the flow takes the
step's error path."""

import asyncio
from dataclasses import dataclass, field

import httpx
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from app.core import whatsapp_client as whatsapp
from app.core.settings import settings
from app.core.whatsapp_client import WhatsApp
from app.utils.flow_media import FlowObjects, needs_upload
from app.models.flows import FlowMedia
from app.repositories.flows import FlowRepository
from app.services.inbox import queue_sent, settle_sent, stable
from app.utils.flow_messages import MEDIA_REF, ContactInfo, build_message
from app.models.templates import utcnow
from app.core.whatsapp_connection import reload_into_settings


# No access token here: activity inputs are stored in plain text in Temporal's history and UI.
@dataclass
class SendSessionMessageInput:
    phone_number_id: str
    to: str
    node_type: str
    properties: dict
    contact_name: str = ""
    # Quote this message (the one that started the flow).
    reply_to: str | None = None
    # Comes back in a WhatsApp Flow's reply, so the reply finds its run.
    flow_token: str = ""
    # {{trigger.text}} and saved answers ({{vars.<name>}}), by full variable name.
    variables: dict[str, str] = field(default_factory=dict)


async def _upload(meta: WhatsApp, data: SendSessionMessageInput, media: FlowMedia) -> str:
    path = FlowObjects().path(media.object_key)
    if not path.is_file():
        raise ApplicationError(f"The file {media.filename} is no longer stored", type="MissingFile", non_retryable=True)
    with path.open("rb") as f:
        media_id = await meta.upload_message_media(file_name=media.filename, file_type=media.mime, content=f,
                                                   phone_number_id=data.phone_number_id)
    async with AsyncSession(_engine(), expire_on_commit=False) as session:
        await FlowRepository(session).record_meta_upload(media.id, media_id, data.phone_number_id, utcnow())
    return media_id


def _engine():
    from app.core.db import engine
    return engine


def _media_slot(content) -> dict | None:
    """The object holding a library-file placeholder, wherever the message nests it."""
    if isinstance(content, dict):
        if MEDIA_REF in content:
            return content
        children = content.values()
    elif isinstance(content, list):
        children = content
    else:
        return None
    return next((slot for child in children if (slot := _media_slot(child)) is not None), None)


@activity.defn
async def send_session_message(data: SendSessionMessageInput) -> str:
    """Returns the sent message's WhatsApp ID."""
    contact = ContactInfo(phone=data.to, name=data.contact_name, variables=data.variables)
    kind, content = build_message(data.node_type, data.properties, contact, flow_token=data.flow_token)
    if kind == "text" and not content["body"]:
        raise ApplicationError("The message is empty once its variables are filled in", type="Empty", non_retryable=True)
    if kind == "interactive" and "body" not in content and content["type"] not in ("product", "product_list"):
        raise ApplicationError("The message is empty once its variables are filled in", type="Empty", non_retryable=True)

    # At most one library file per message: a media step's file or a buttons header.
    slot, media = _media_slot(content), None
    if slot is not None:
        async with AsyncSession(_engine()) as session:
            media = await FlowRepository(session).get_media(slot.pop(MEDIA_REF))
        if media is None:
            raise ApplicationError("The step's file was deleted", type="MissingFile", non_retryable=True)

    async with AsyncSession(_engine()) as session:
        await reload_into_settings(session)
    meta = whatsapp.connect(settings.meta_access_token, timeout=httpx.Timeout(60.0, connect=10.0))
    info = activity.info()
    # The same thread message for every attempt of this step.
    mid = stable("flow", info.workflow_id, info.workflow_run_id, info.activity_id)
    try:
        fresh = media is not None and needs_upload(media, data.phone_number_id)
        for attempt in range(2):
            if media is not None:
                slot["id"] = await _upload(meta, data, media) if fresh else media.meta_media_id
            # In the thread before it's sent, so the callback data lets even the first status find it.
            callback = await _inbox(queue_sent, data.phone_number_id, data.to, mid, kind, content)
            try:
                body = await meta.send(data.to, kind, content, reply_to=data.reply_to, callback_data=callback,
                                       phone_number_id=data.phone_number_id)
                break
            except whatsapp.MetaApiError as error:
                # A reused media ID may have been deleted on Meta's side: upload once more.
                if error.retryable or error.maybe_sent or media is None or fresh or attempt:
                    raise
                fresh = True
    except whatsapp.MetaApiError as error:
        if error.retryable:
            if info.retry_policy and info.retry_policy.maximum_attempts and info.attempt >= info.retry_policy.maximum_attempts:
                await _inbox(settle_sent, mid, "FAILED", error=error.message)
            raise  # never reached Meta, or Meta asked to retry
        if error.maybe_sent:
            await _inbox(settle_sent, mid, "UNKNOWN", error="No answer from WhatsApp; it may or may not have arrived.")
            raise ApplicationError("No answer from WhatsApp; the message may or may not have been sent",
                                   type="Unknown", non_retryable=True) from error
        await _inbox(settle_sent, mid, "FAILED", error=error.message, response={"error": error.payload})
        raise ApplicationError(error.message, {"status": error.status_code, "code": error.code},
                               type="Refused", non_retryable=True) from error
    messages = body.get("messages") or [{}]
    wamid = str(messages[0].get("id", ""))
    await _inbox(settle_sent, mid, "ACCEPTED", wamid=wamid, kind=kind, content=content)
    return wamid


async def _inbox(step, *args, **kwargs):
    """Best effort: the thread copy of a step never fails or repeats the send. Bounded, as running
    past the activity's timeout would make Temporal send it again."""
    try:
        async with AsyncSession(_engine(), expire_on_commit=False) as session:
            return await asyncio.wait_for(step(session, *args, **kwargs), 15)
    except Exception:
        activity.logger.exception("Could not update the inbox copy of a flow message")
        return None

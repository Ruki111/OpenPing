"""Sends one message step (text, media, location or contact cards) to the contact.

Errors decide what Temporal does next: if the request never reached Meta (no connection, 429,
5xx) it is retried; if Meta refused it (4xx), or it may have arrived but no answer came back,
it is not retried, so a contact never gets the same message twice, and the flow takes the
step's error path."""

from dataclasses import dataclass, field

import httpx
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity
from temporalio.exceptions import ApplicationError

from modules.environment_variable_settings import settings
from modules.flow_workflow.media import FlowMedia, FlowObjects, needs_upload
from modules.flow_workflow.messages import MEDIA_REF, ContactInfo, build_message
from modules.templates.model import utcnow
from modules.whatsapp.connection import reload_into_settings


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


class _Refused(Exception):
    def __init__(self, status: int, error: dict):
        self.status, self.code = status, error.get("code")
        self.message = error.get("error_user_msg") or error.get("message") or f"WhatsApp refused the request ({status})"
        super().__init__(self.message)


# Positional-only, so a form upload's `data=` reaches httpx instead of clashing with `data`.
async def _graph(client: httpx.AsyncClient, data: SendSessionMessageInput, path: str, /, **kwargs) -> dict:
    url = f"https://graph.facebook.com/{settings.meta_graph_version}/{data.phone_number_id}/{path}"
    try:
        resp = await client.post(url, headers={"Authorization": f"Bearer {settings.meta_access_token}"}, **kwargs)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise  # never reached Meta: retry
    except httpx.HTTPError as error:
        raise ApplicationError(f"No answer from WhatsApp ({type(error).__name__}); the message may or may not "
                               "have been sent", type="Unknown", non_retryable=True) from error
    body = resp.json() if resp.headers.get("content-type", "").startswith(("application/json", "text/javascript")) else {}
    if resp.status_code == 429 or resp.status_code >= 500:
        resp.raise_for_status()  # retry
    if resp.is_error or "error" in body:
        raise _Refused(resp.status_code, body.get("error") or {})
    return body


async def _upload(client: httpx.AsyncClient, data: SendSessionMessageInput, media: FlowMedia) -> str:
    path = FlowObjects().path(media.object_key)
    if not path.is_file():
        raise ApplicationError(f"The file {media.filename} is no longer stored", type="MissingFile", non_retryable=True)
    with path.open("rb") as f:
        body = await _graph(client, data, "media", data={"messaging_product": "whatsapp", "type": media.mime},
                            files={"file": (media.filename, f, media.mime)})
    if not body.get("id"):
        raise _Refused(200, {"message": "WhatsApp returned no media ID for the upload"})
    async with AsyncSession(_engine(), expire_on_commit=False) as session:
        row = await session.get(FlowMedia, media.id)
        if row:
            row.meta_media_id, row.meta_phone_number_id, row.meta_uploaded_at = str(body["id"]), data.phone_number_id, utcnow()
            session.add(row)
            await session.commit()
    return str(body["id"])


def _engine():
    from modules.db.session import engine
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
            media = await session.get(FlowMedia, slot.pop(MEDIA_REF))
        if media is None:
            raise ApplicationError("The step's file was deleted", type="MissingFile", non_retryable=True)

    async with AsyncSession(_engine()) as session:
        await reload_into_settings(session)
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
        try:
            fresh = media is not None and needs_upload(media, data.phone_number_id)
            for attempt in range(2):
                if media is not None:
                    slot["id"] = await _upload(client, data, media) if fresh else media.meta_media_id
                payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": data.to, "type": kind, kind: content}
                if data.reply_to:
                    payload["context"] = {"message_id": data.reply_to}
                try:
                    body = await _graph(client, data, "messages", json=payload)
                    break
                except _Refused:
                    # A reused media ID may have been deleted on Meta's side: upload once more.
                    if media is None or fresh or attempt:
                        raise
                    fresh = True
        except _Refused as error:
            raise ApplicationError(error.message, {"status": error.status, "code": error.code},
                                   type="Refused", non_retryable=True) from error
    messages = body.get("messages") or [{}]
    return str(messages[0].get("id", ""))

"""Routes each message a contact sends us. If a run is waiting for that contact's reply, the
message is its answer; otherwise every live flow starts and its trigger node decides whether the
rest of it runs."""

from datetime import datetime, timezone

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.common import WorkflowIDReusePolicy
from temporalio.service import RPCError, RPCStatusCode
from temporalio.exceptions import WorkflowAlreadyStartedError

from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.flow_workflow.messages import payload_tag, reply_of
from modules.flow_workflow.model import FlowWait, FlowWorkflow
from modules.inbox.service import active_scope
from modules.temporal.client import FLOW_TASK_QUEUE, get_client
from modules.temporal.workflows.flow_workflow import FlowWorkflow as FlowRun
from modules.temporal.workflows.flow_workflow import FlowWorkflowInput
from modules.templates.model import utcnow
from modules.whatsapp.connection import uses_environment


def _text_and_source(message: dict) -> tuple[str, str] | None:
    kind = message.get("type")
    text, source = None, None
    if kind == "text":
        text, source = (message.get("text") or {}).get("body"), "text"
    elif kind == "button":
        text, source = (message.get("button") or {}).get("text"), "button_reply"
    elif kind == "interactive":
        interactive = message.get("interactive") or {}
        for source in ("button_reply", "list_reply"):
            if source in interactive:
                text = interactive[source].get("title")
                break
    elif kind in ("image", "video", "document"):
        text, source = (message.get(kind) or {}).get("caption"), "media_caption"
    return (text, source) if text else None


def _sent_at(message: dict) -> str | None:
    """When the contact sent it, which starts the 24-hour reply window."""
    try:
        return datetime.fromtimestamp(int(message["timestamp"]), timezone.utc).isoformat()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


async def _answer_wait(session: AsyncSession, client, phone_number_id: str, message: dict) -> bool:
    """Hands the message to the run waiting on this contact: the run whose WhatsApp Flow it submits,
    else the newest. False if none is."""
    reply = reply_of(message)
    waits = (await session.exec(
        select(FlowWait)
        .where(FlowWait.phone_number_id == phone_number_id, FlowWait.contact_phone == str(message["from"]),
               FlowWait.expires_at > utcnow())
        .order_by(FlowWait.created_at.desc())
    )).all()
    # A Flow's submission carries its run's workflow ID as the flow token, and a template's quick
    # reply the tag of the run and step that sent it (messages.quick_reply_payload).
    tag = str((reply["fields"] or {}).get("id") or "").partition(":")[0] if reply["type"] == "button" else None

    def sent_it(wait: FlowWait) -> bool:
        return wait.workflow_id == reply["flow_token"] or (tag and tag == payload_tag(f"{wait.workflow_id}:{wait.node_id}"))

    for wait in sorted(waits, key=lambda w: not sent_it(w)):
        try:
            await client.get_workflow_handle(wait.workflow_id).signal(FlowRun.reply, reply)
            return True
        except RPCError as error:
            if error.status != RPCStatusCode.NOT_FOUND:
                raise
            # The run has ended without clearing its row (e.g. it was terminated).
            await session.delete(wait)
            await session.commit()
    return False


async def start_flows(session: AsyncSession, messages: list[dict]) -> None:
    if not messages:
        return
    _, phone_number_id, connection = await active_scope(session)
    access_token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
    # Only checked here: the send activity reads the token itself.
    if not (access_token and phone_number_id):
        return
    flows = (await session.exec(select(FlowWorkflow).where(FlowWorkflow.status == "live"))).all()

    client = await get_client()
    for message in messages:
        if not message.get("id") or not message.get("from"):
            continue
        # A run asked them something: this is their answer, even if it also matches a keyword.
        # Switching a flow off doesn't stop its runs that are already waiting.
        if await _answer_wait(session, client, phone_number_id, message):
            continue
        parsed = _text_and_source(message)
        if parsed is None:
            continue
        text, source = parsed
        # Stored by the inbox from the contact's WhatsApp profile, just before this runs.
        contact = (await session.exec(select(Contact).where(Contact.phone_digits == str(message["from"])))).first()
        for flow in flows:
            try:
                await client.start_workflow(
                    FlowRun.run,
                    FlowWorkflowInput(
                        graph=flow.graph,
                        contact_phone=str(message["from"]),
                        message=text,
                        source=source,
                        phone_number_id=phone_number_id,
                        message_id=str(message["id"]),
                        received_at=_sent_at(message),
                        contact_name=contact.name if contact else "",
                    ),
                    # One run per flow per wamid, so a webhook redelivery is a no-op.
                    id=f"flow-{flow.id}-{message['id']}",
                    task_queue=FLOW_TASK_QUEUE,
                    id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                )
            except WorkflowAlreadyStartedError:
                pass

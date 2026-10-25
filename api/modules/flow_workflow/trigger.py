"""Starts every live flow for each message a contact sends us. The flow's
trigger node then decides whether the rest of it runs."""

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from modules.environment_variable_settings import settings
from modules.flow_workflow.model import FlowWorkflow
from modules.inbox.service import active_scope
from modules.temporal.client import FLOW_TASK_QUEUE, get_client
from modules.temporal.workflows.flow_workflow import FlowWorkflow as FlowRun
from modules.temporal.workflows.flow_workflow import FlowWorkflowInput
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


async def start_flows(session: AsyncSession, messages: list[dict]) -> None:
    if not messages:
        return
    flows = (await session.exec(select(FlowWorkflow).where(FlowWorkflow.status == "live"))).all()
    if not flows:
        return
    _, phone_number_id, connection = await active_scope(session)
    access_token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
    # Only checked here: the send activity reads the token itself.
    if not (access_token and phone_number_id):
        return

    client = await get_client()
    for message in messages:
        parsed = _text_and_source(message)
        if parsed is None or not message.get("id") or not message.get("from"):
            continue
        text, source = parsed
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
                    ),
                    # One run per flow per wamid, so a webhook redelivery is a no-op.
                    id=f"flow-{flow.id}-{message['id']}",
                    task_queue=FLOW_TASK_QUEUE,
                    id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                )
            except WorkflowAlreadyStartedError:
                pass

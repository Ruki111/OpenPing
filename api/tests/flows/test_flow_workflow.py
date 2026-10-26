"""FlowWorkflow keeps the WhatsApp access token out of Temporal: workflow and activity inputs are
stored in plain text in its history and shown in its UI. Offline: Temporal's test server, the real
workflow and activities, with Meta and the connection lookup stubbed."""

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from modules.environment_variable_settings import settings
from modules.temporal.activities import send_session_message as session_module
from modules.temporal.activities import send_template_message as activity_module
from modules.temporal.activities.send_session_message import send_session_message
from modules.temporal.activities.send_template_message import send_template_message
from modules.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger
from modules.temporal.workflows.flow_workflow import FlowWorkflow, FlowWorkflowInput

TOKEN = f"EAAG-secret-{uuid4()}"
GRAPH = {
    "nodes": [
        {"id": "t", "type": "keyword_trigger", "properties": {"keywords": ["hi"]}},
        {"id": "s", "type": "send_template_message",
         "properties": {"template_name": "hello_world", "language_code": "en_US"}},
        {"id": "m", "type": "send_text", "properties": {"text": "Thanks for writing in"}},
    ],
    "edges": [{"source": "t", "source_port": "out", "target": "s"}, {"source": "s", "source_port": "out", "target": "m"}],
}
failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


async def main() -> int:
    async def connected(session):
        settings.meta_access_token = TOKEN  # what the saved connection holds when the step runs

    response = MagicMock(json=lambda: {"messages": [{"id": "wamid.x"}]}, raise_for_status=lambda: None,
                         status_code=200, is_error=False, headers={"content-type": "application/json"})
    post = AsyncMock(return_value=response)
    queue = f"test-{uuid4()}"
    with patch.object(activity_module, "reload_into_settings", connected), \
            patch.object(session_module, "reload_into_settings", connected), \
            patch("httpx.AsyncClient.post", post):
        async with await WorkflowEnvironment.start_time_skipping() as env:
            async with Worker(env.client, task_queue=queue, workflows=[FlowWorkflow],
                              activities=[keyword_trigger, send_template_message, send_session_message]):
                handle = await env.client.start_workflow(
                    FlowWorkflow.run,
                    FlowWorkflowInput(graph=GRAPH, contact_phone="15550001111", message="hi there",
                                      source="text", phone_number_id="123"),
                    id=f"flow-{uuid4()}", task_queue=queue,
                )
                await asyncio.wait_for(handle.result(), timeout=30)
                # Raw event bytes: payloads appear as stored (to_json would base64 them).
                history = b"".join(e.SerializeToString() for e in (await handle.fetch_history()).events)

    check("the template and the text step were sent", post.await_count == 2)
    check("each send used the token read at run time",
          all(c.kwargs["headers"].get("Authorization") == f"Bearer {TOKEN}" for c in post.await_args_list))
    check("the token is nowhere in Temporal's stored history", TOKEN.encode() not in history)
    check("the history does hold the inputs (the check above looks in the right place)",
          b"15550001111" in history and b"hello_world" in history and b"Thanks for writing in" in history)

    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

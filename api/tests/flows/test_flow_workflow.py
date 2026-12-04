"""FlowWorkflow keeps the WhatsApp access token out of Temporal: workflow and activity inputs are
stored in plain text in its history and shown in its UI. Offline: Temporal's test server, the real
workflow and activities, with Meta and the connection lookup stubbed."""

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import timedelta
from uuid import uuid4

from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from app.core.settings import settings
from app.temporal.activities import send_session_message as session_module
from app.temporal.activities import send_template_message as activity_module
from app.temporal.activities.flow_waits import LastInboundInput
from app.temporal.activities.send_session_message import send_session_message
from app.temporal.activities.send_template_message import send_template_message
from app.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger
from app.temporal.workflows.flow_workflow import FlowWorkflow, FlowWorkflowInput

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
# The same flow, but the trigger pauses 5 minutes and the template step 2 days before going on.
PAUSED = {**GRAPH, "nodes": [
    {**GRAPH["nodes"][0], "properties": {**GRAPH["nodes"][0]["properties"], "pause": {"amount": 5, "unit": "minutes"}}},
    {**GRAPH["nodes"][1], "properties": {**GRAPH["nodes"][1]["properties"], "pause": {"amount": 2, "unit": "days"}}},
    GRAPH["nodes"][2]]}
failures: list[str] = []
# What the inbox says about the contact's last message: set per run.
latest_inbound: list[str | None] = [None]


@activity.defn(name="last_inbound")
async def fake_last_inbound(data: LastInboundInput) -> str | None:
    return latest_inbound[0]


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
            patch("httpx.AsyncClient.request", post):
        async with await WorkflowEnvironment.start_time_skipping() as env:
            async with Worker(env.client, task_queue=queue, workflows=[FlowWorkflow],
                              activities=[keyword_trigger, send_template_message, send_session_message, fake_last_inbound]):
                handle = await env.client.start_workflow(
                    FlowWorkflow.run,
                    FlowWorkflowInput(graph=GRAPH, contact_phone="15550001111", message="hi there",
                                      source="text", phone_number_id="123"),
                    id=f"flow-{uuid4()}", task_queue=queue,
                )
                await asyncio.wait_for(handle.result(), timeout=30)
                # Raw event bytes: payloads appear as stored (to_json would base64 them).
                history = b"".join(e.SerializeToString() for e in (await handle.fetch_history()).events)

                async def paused_run(wrote_during_pause: bool):
                    """The contact wrote when the run started; maybe again during the 2-day pause."""
                    started = await env.get_current_time()
                    latest_inbound[0] = (started + timedelta(days=1, hours=12)).isoformat() if wrote_during_pause else None
                    before = post.await_count
                    handle = await env.client.start_workflow(
                        FlowWorkflow.run,
                        FlowWorkflowInput(graph=PAUSED, contact_phone="15550001111", message="hi there", source="text",
                                          phone_number_id="123", received_at=started.isoformat()),
                        id=f"flow-{uuid4()}", task_queue=queue,
                    )
                    await asyncio.wait_for(handle.result(), timeout=30)
                    events = (await handle.fetch_history()).events
                    timers = [e.timer_started_event_attributes.start_to_fire_timeout.ToSeconds()
                              for e in events if e.HasField("timer_started_event_attributes")]
                    return post.await_count - before, timers, await env.get_current_time() - started

                kept_open = await paused_run(wrote_during_pause=True)
                went_quiet = await paused_run(wrote_during_pause=False)

    check("the template and the text step were sent", post.await_count == 2 + 2 + 1)
    check("each pause is one timer: 5 minutes after the trigger, 2 days after the template",
          kept_open[1] == [5 * 60, 2 * 24 * 3600] and went_quiet[1] == [5 * 60, 2 * 24 * 3600])
    check("the paused run went on only after the pauses", kept_open[2] >= timedelta(days=2, minutes=5))
    check("a message during the pause kept the window open: the text step was sent", kept_open[0] == 2)
    check("with no message since the start, the window closed during the pause: the text step wasn't sent",
          went_quiet[0] == 1)
    check("each send used the token read at run time",
          all(c.kwargs["headers"].get("Authorization") == f"Bearer {TOKEN}" for c in post.await_args_list))
    check("the token is nowhere in Temporal's stored history", TOKEN.encode() not in history)
    check("the history does hold the inputs (the check above looks in the right place)",
          b"15550001111" in history and b"hello_world" in history and b"Thanks for writing in" in history)

    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

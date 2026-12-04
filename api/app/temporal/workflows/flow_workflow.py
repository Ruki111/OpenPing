import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from app.utils.flow_messages import classify_reply, saved_answer
    from app.utils.node_catalog import NODE_CATALOG, WAIT_TIMEOUTS, Pause
    from app.temporal.activities.flow_waits import LastInboundInput, RegisterWaitInput, clear_wait, last_inbound, register_wait
    from app.temporal.activities.one_time_code import one_time_code
    from app.temporal.activities.send_session_message import (
        SendSessionMessageInput,
        send_session_message,
    )
    from app.temporal.activities.send_template_message import (
        SendTemplateMessageInput,
        send_template_message,
    )
    from app.temporal.activities.trigger_nodes.keyword_trigger import (
        KeywordTriggerInput,
        keyword_trigger,
    )

# Runs from before this patch sent templates with send_template_message, holding only body values.
TEMPLATE_STEPS = "template-steps-v2"
# Guards against a graph that loops back on itself.
MAX_STEPS = 100
# WhatsApp delivers free-form messages only this long after the contact's last message.
SESSION_WINDOW = timedelta(hours=24)
ACTIVITY_OPTIONS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "retry_policy": RetryPolicy(maximum_attempts=3),
}
# A session send may upload a file and send twice, each request allowed 60s: a shorter limit would
# retry an upload that is still going, and could repeat a message already sent.
SESSION_SEND_OPTIONS = {**ACTIVITY_OPTIONS, "start_to_close_timeout": timedelta(minutes=5)}


@dataclass
class FlowWorkflowInput:
    graph: dict  # flow_workflows.graph, already validated by schemas.FlowGraph
    contact_phone: str
    message: str
    source: str
    phone_number_id: str  # no access token: workflow inputs are stored in Temporal in plain text
    # The message that started the run: its WhatsApp ID (for quoting) and when the contact sent it
    # (ISO 8601), which opened the 24-hour window. Older runs started without them.
    message_id: str | None = None
    received_at: str | None = None
    contact_name: str = ""


@workflow.defn
class FlowWorkflow:
    def __init__(self) -> None:
        self._waiting = False
        self._reply: dict | None = None
        # When the contact last wrote to us: the 24-hour window runs from here.
        self._last_inbound: datetime | None = None
        # Answers steps saved (save_as) for later steps' {{vars.<name>}}: "size", "size.id", ...
        self._saved: dict[str, str] = {}
        # Messages this run has already taken: a redelivered one is never a step's answer.
        self._taken: set[str] = set()

    @workflow.signal
    def reply(self, message: dict) -> None:
        """The contact's next message, from the webhook worker (messages.reply_of)."""
        if self._waiting and self._reply is None and message.get("id") not in self._taken:
            self._reply = message
            if message.get("id"):
                self._taken.add(message["id"])

    @workflow.query
    def variables(self) -> dict[str, str]:
        """The answers this run has saved so far, e.g. {"size": "Large", "size.id": "large"}."""
        return dict(self._saved)

    @workflow.run
    async def run(self, data: FlowWorkflowInput) -> None:
        if data.message_id:
            self._taken.add(data.message_id)
        if data.received_at:
            self._last_inbound = datetime.fromisoformat(data.received_at)
        # Settings added to a step type after a flow was saved take their defaults.
        nodes = {
            node["id"]: {**node, "properties": NODE_CATALOG[node["type"]].properties.model_validate(node["properties"]).model_dump()}
            for node in data.graph["nodes"]
        }
        next_node = {(e["source"], e["source_port"]): e["target"] for e in data.graph["edges"]}

        node = next(n for n in nodes.values() if NODE_CATALOG[n["type"]].kind == "trigger")
        for _ in range(MAX_STEPS):
            port = await self._run_node(node, data)
            if port == "out" and (pause := node["properties"].get("pause")):
                await self._pause(Pause.model_validate(pause).seconds(), data)
            target = next_node.get((node["id"], port)) if port else None
            if target is None:
                return
            node = nodes[target]

    async def _run_node(self, node: dict, data: FlowWorkflowInput) -> str | None:
        """Runs one node's activity and returns the output port to follow, or None to stop."""
        props = node["properties"]
        if node["type"] == "keyword_trigger":
            matched = await workflow.execute_activity(
                keyword_trigger,
                KeywordTriggerInput(
                    message_from_potential_contact_or_contact=data.message,
                    source=data.source,
                    # The pause is the run's to take (run), not the keyword match's.
                    **{k: v for k, v in props.items() if k != "pause"},
                ),
                **ACTIVITY_OPTIONS,
            )
            return "out" if matched else None
        if NODE_CATALOG[node["type"]].group == "templates":
            return await self._send_template(node, data)
        if NODE_CATALOG[node["type"]].window == "session":
            return await self._send_session_message(node, data)
        raise ValueError(f"no runner for node type {node['type']!r}")

    async def _pause(self, seconds: int, data: FlowWorkflowInput) -> None:
        """A step's "After a pause". Messages the contact sends meanwhile go to the inbox, not this
        run, but they keep the 24-hour window open: read when they last wrote before going on."""
        await workflow.sleep(timedelta(seconds=seconds))
        try:
            latest = await workflow.execute_activity(
                last_inbound, LastInboundInput(data.phone_number_id, data.contact_phone), **ACTIVITY_OPTIONS)
        except ActivityError as error:
            # The window as last known: a session step may then take its closed-window path.
            workflow.logger.warning("Could not read the contact's last message: %s", error.cause or error)
            return
        if latest:
            at = datetime.fromisoformat(latest)
            if self._last_inbound is None or at > self._last_inbound:
                self._last_inbound = at

    def _window_open(self, data: FlowWorkflowInput) -> bool:
        if self._last_inbound is None:
            return True
        return workflow.now() - self._last_inbound < SESSION_WINDOW

    async def _start_waiting(self, node: dict, data: FlowWorkflowInput) -> None:
        """Registers the wait before the question is sent, so the webhook already hands this run a
        reply however soon it comes."""
        timeout = WAIT_TIMEOUTS[node["properties"]["reply_timeout"]]
        # Waiting before the row exists, so a reply that races the activity isn't dropped.
        self._waiting, self._reply = True, None
        await workflow.execute_activity(
            register_wait,
            RegisterWaitInput(workflow.info().workflow_id, data.phone_number_id, data.contact_phone, node["id"], timeout),
            **ACTIVITY_OPTIONS,
        )

    async def _stop_waiting(self) -> None:
        self._waiting = False
        await workflow.execute_activity(clear_wait, workflow.info().workflow_id, **ACTIVITY_OPTIONS)

    async def _await_reply(self, node: dict, data: FlowWorkflowInput) -> str:
        """Waits for the contact to answer a step; returns the port for their reply, or "timeout"."""
        props = node["properties"]
        workflow_id = workflow.info().workflow_id
        try:
            await workflow.wait_condition(lambda: self._reply is not None,
                                          timeout=timedelta(seconds=WAIT_TIMEOUTS[props["reply_timeout"]]))
        except asyncio.TimeoutError:
            pass
        await self._stop_waiting()
        reply = self._reply
        if name := props.get("save_as"):
            # A step that runs again (a loop) replaces its last answer, or clears it on no reply.
            self._saved = {k: v for k, v in self._saved.items() if k != name and not k.startswith(f"{name}.")}
            if reply is not None:
                self._saved.update({f"{name}.{part}" if part else name: value for part, value in saved_answer(reply).items()})
        if reply is None:
            return "timeout"
        try:
            self._last_inbound = datetime.fromtimestamp(int(reply.get("timestamp")), timezone.utc)
        except (TypeError, ValueError, OverflowError, OSError):
            self._last_inbound = workflow.now()
        return classify_reply(node["type"], props, reply, flow_token=self._token(node))

    def _token(self, node: dict) -> str:
        """Identifies a step's message in the contact's reply: the run for a WhatsApp Flow, the run
        and step for a template's quick replies (messages.quick_reply_payload)."""
        workflow_id = workflow.info().workflow_id
        return f"{workflow_id}:{node['id']}" if NODE_CATALOG[node["type"]].group == "templates" else workflow_id

    async def _send(self, node_type: str, props: dict, data: FlowWorkflowInput, token: str | None = None) -> None:
        if NODE_CATALOG[node_type].group == "templates" and not workflow.patched(TEMPLATE_STEPS):
            # A run started before templates were sent like other steps keeps the old activity, and
            # sends what it did then: the body values as typed.
            body = [{"type": "text", "text": v["value"], **({} if v["token"].isdigit() else {"parameter_name": v["token"]})}
                    for v in props["body"]]
            await workflow.execute_activity(
                send_template_message,
                SendTemplateMessageInput(data.phone_number_id, data.contact_phone, props["template_name"], props["language_code"],
                                         [{"type": "body", "parameters": body}] if body else []),
                **ACTIVITY_OPTIONS,
            )
            return
        await workflow.execute_activity(
            send_session_message,
            SendSessionMessageInput(
                phone_number_id=data.phone_number_id,
                to=data.contact_phone,
                node_type=node_type,
                properties=props,
                contact_name=data.contact_name,
                reply_to=data.message_id if props.get("reply_to_trigger") else None,
                flow_token=token or workflow.info().workflow_id,
                variables={"trigger.text": data.message, **{f"vars.{k}": v for k, v in self._saved.items()}},
            ),
            **SESSION_SEND_OPTIONS,
        )

    async def _send_template(self, node: dict, data: FlowWorkflowInput) -> str:
        """Templates send any time. "out" once sent, "error" if WhatsApp refused it; one that waits
        follows the contact's answer instead (a quick reply, or a call permission answer)."""
        props = node["properties"]
        if props.get("code_source") == "generate":
            # A fresh one-time password for this run, kept for later steps as {{vars.<save_as>}}.
            code = await workflow.execute_activity(one_time_code, int(props["code_length"]), **ACTIVITY_OPTIONS)
            props = {**props, "code": code}
            if props["save_as"]:
                self._saved[props["save_as"]] = code
        waits = "out" not in NODE_CATALOG[node["type"]].ports(props)
        try:
            if waits:
                await self._start_waiting(node, data)
            try:
                await self._send(node["type"], props, data, self._token(node))
            except ActivityError:
                if waits:
                    await self._stop_waiting()
                raise
        except ActivityError as error:
            workflow.logger.warning("Step %s not sent: %s", node["id"], error.cause or error)
            return "error"
        return await self._await_reply(node, data) if waits else "out"

    async def _send_session_message(self, node: dict, data: FlowWorkflowInput) -> str:
        """"out" once sent (or skipped), "error" if it couldn't be."""
        props = node["properties"]
        try:
            if self._window_open(data):
                waits = props.get("wait_for_reply")
                if waits:
                    await self._start_waiting(node, data)
                try:
                    await self._send(node["type"], props, data)
                except ActivityError:
                    if waits:
                        await self._stop_waiting()
                    raise
                if waits:
                    return await self._await_reply(node, data)
                return "out"
            fallback = props.get("if_window_closed", "error")
            # A step that waits has no "out": the contact never got the question, so "No reply".
            onward = "timeout" if props.get("wait_for_reply") else "out"
            workflow.logger.info("Step %s: 24-hour window closed, %s", node["id"], fallback)
            if fallback == "skip":
                return onward
            if fallback == "template":
                # Its own token: a tap on the fallback's quick replies answers no step.
                await self._send("send_template_message", props["fallback_template"], data,
                                 f"{workflow.info().workflow_id}:{node['id']}:fallback")
                return onward
            return "error"
        except ActivityError as error:
            workflow.logger.warning("Step %s not sent: %s", node["id"], error.cause or error)
            return "error"

"""Temporal dev server (downloaded on first run): how a run moves through message steps, with
the activities replaced. uv run python -m tests.flows.test_flow_steps"""
import asyncio
import uuid
from datetime import timedelta

from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from modules.flow_workflow.messages import quick_reply_payload
from modules.flow_workflow.node_catalog import WAIT_TIMEOUTS
from modules.temporal.activities.flow_waits import RegisterWaitInput
from modules.temporal.activities.one_time_code import one_time_code
from modules.temporal.activities.send_session_message import SendSessionMessageInput
from modules.temporal.activities.send_template_message import SendTemplateMessageInput
from modules.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger
from modules.temporal.workflows.flow_workflow import FlowWorkflow, FlowWorkflowInput

sent: list[tuple] = []
refuse: set[str] = set()
# What each send could fill its {{variables}} from, by the step's text.
filled: dict[str, dict] = {}
# Wait registrations, sends and clears, in the order the run made them.
calls: list[str] = []


@activity.defn(name="send_session_message")
async def fake_session(data: SendSessionMessageInput) -> str:
    calls.append("send")
    if {data.properties.get(k) for k in ("text", "body", "template_name") if isinstance(data.properties.get(k), str)} & refuse:
        raise ApplicationError("(#131026) Message undeliverable", type="Refused", non_retryable=True)
    if data.node_type.startswith("send_template"):
        sent.append(("template", data.properties["template_name"]))
        filled[data.properties["template_name"]] = {**data.variables, "code": data.properties.get("code")}
        return "wamid.out"
    sent.append((data.node_type, data.properties.get("text"), data.reply_to, data.contact_name))
    filled[data.properties.get("text")] = data.variables
    return "wamid.out"


waits: dict[str, asyncio.Event] = {}
# The step each run is waiting at.
waiting_at: dict[str, str] = {}


@activity.defn(name="register_wait")
async def fake_register_wait(data: RegisterWaitInput) -> None:
    calls.append("register")
    waiting_at[data.workflow_id] = data.node_id
    waits.setdefault(data.workflow_id, asyncio.Event()).set()


@activity.defn(name="clear_wait")
async def fake_clear_wait(workflow_id: str) -> None:
    calls.append("clear")
    waiting_at.pop(workflow_id, None)
    waits.pop(workflow_id, None)


@activity.defn(name="send_template_message")
async def fake_template(data: SendTemplateMessageInput) -> dict:
    sent.append(("template", data.template_name))
    return {}


def text_node(node_id, text, **props):
    return {"id": node_id, "type": "send_text", "position": {"x": 0, "y": 0}, "properties": {"text": text, **props}}


def template_node(node_id, name):
    return {"id": node_id, "type": "send_template_message", "position": {"x": 0, "y": 0},
            "properties": {"template_name": name, "language_code": "en", "components": []}}


def flow(*nodes, edges):
    trigger = {"id": "t", "type": "keyword_trigger", "position": {"x": 0, "y": 0}, "properties": {
        "keywords": ["hi"], "match_mode": "contains", "whole_words": True, "ignore_case_accents": True,
        "ignore_spaces_emoji": True, "look_in": ["text"]}}
    return {"nodes": [trigger, *nodes], "edges": [{"id": f"e{i}", "source": s, "source_port": p, "target": t}
                                                  for i, (s, p, t) in enumerate(edges)]}


async def run_flow(env, graph, hours_ago):
    """hours_ago: how long before the run the contact's message came in; None if not known."""
    received_at = None if hours_ago is None else (await env.get_current_time() - timedelta(hours=hours_ago)).isoformat()
    sent.clear()
    await env.client.execute_workflow(
        FlowWorkflow.run,
        FlowWorkflowInput(graph=graph, contact_phone="919800000000", message="hi", source="text",
                          phone_number_id="1", message_id="wamid.in", received_at=received_at, contact_name="Asha"),
        id=str(uuid.uuid4()), task_queue="test")
    return list(sent)


async def main():
    # A real-time server: the time-skipping one moves its clock while idle, which moves the window.
    async with await WorkflowEnvironment.start_local() as env:
        async with Worker(env.client, task_queue="test", workflows=[FlowWorkflow],
                          activities=[keyword_trigger, fake_session, fake_template, fake_register_wait, fake_clear_wait, one_time_code]):
            now, stale = 0, 25
            # Sent: "out" is followed; quoting passes the trigger's wamid.
            g = flow(text_node("a", "Hello", reply_to_trigger=True), text_node("b", "Next"), text_node("c", "Oops"),
                     edges=[("t", "out", "a"), ("a", "out", "b"), ("a", "error", "c")])
            assert await run_flow(env, g, now) == [("send_text", "Hello", "wamid.in", "Asha"), ("send_text", "Next", None, "Asha")]

            # Refused by WhatsApp: the error path, not "out".
            refuse.add("Hello")
            assert await run_flow(env, g, now) == [("send_text", "Oops", None, "Asha")]
            # ... and with nothing on the error port the run just ends.
            g_no_error = flow(text_node("a", "Hello"), text_node("b", "Next"), edges=[("t", "out", "a"), ("a", "out", "b")])
            assert await run_flow(env, g_no_error, now) == []
            refuse.clear()

            # Window closed: each fallback. Templates show which way the run went; they need no window.
            def closed(choice, **extra):
                return flow(text_node("a", "Hello", if_window_closed=choice, **extra), template_node("b", "next"), template_node("c", "oops"),
                            edges=[("t", "out", "a"), ("a", "out", "b"), ("a", "error", "c")])
            assert await run_flow(env, closed("skip"), stale) == [("template", "next")]
            assert await run_flow(env, closed("error"), stale) == [("template", "oops")]
            fallback = {"template_name": "follow_up", "language_code": "en", "components": []}
            assert await run_flow(env, closed("template", fallback_template=fallback), stale) == [
                ("template", "follow_up"), ("template", "next")]
            # 23 hours in, it still sends.
            assert await run_flow(env, closed("error"), 23) == [("send_text", "Hello", None, "Asha"), ("template", "next")]
            # Runs started before the window was tracked behave as if it is open.
            assert await run_flow(env, closed("error"), None) == [("send_text", "Hello", None, "Asha"), ("template", "next")]
            await waiting(env)
            await saving(env)
            await templates(env)
    print("ok")


async def waiting(env):
    """Reply buttons that wait: a tap follows its button, anything else "other", silence "timeout"."""
    buttons = {"id": "q", "type": "send_buttons", "position": {"x": 0, "y": 0}, "properties": {
        "body": "Offers?", "buttons": [{"key": "k1", "title": "Yes", "id": "yes"}, {"key": "k2", "title": "No", "id": "no"}]}}
    g = flow(buttons, template_node("y", "said_yes"), template_node("n", "said_no"), template_node("o", "other"),
             template_node("z", "no_reply"),
             edges=[("t", "out", "q"), ("q", "k1", "y"), ("q", "k2", "n"), ("q", "other", "o"), ("q", "timeout", "z")])

    async def answer(message):
        sent.clear()
        calls.clear()
        wid = str(uuid.uuid4())
        handle = await env.client.start_workflow(
            FlowWorkflow.run,
            FlowWorkflowInput(graph=g, contact_phone="919800000000", message="hi", source="text",
                              phone_number_id="1", message_id="wamid.in", received_at=None, contact_name="Asha"),
            id=wid, task_queue="test")
        await asyncio.wait_for(waits.setdefault(wid, asyncio.Event()).wait(), 20)
        if message:
            await handle.signal(FlowWorkflow.reply, message)
        await handle.result()
        return [x for x in sent if x[0] == "template"]

    tap = {"id": "w2", "type": "interactive", "timestamp": "1800000000", "reply_type": "button_reply", "reply_id": "no"}
    assert await answer(tap) == [("template", "said_no")]
    # The wait is registered before the question goes out, so even an instant reply finds the run.
    assert calls == ["register", "send", "clear", "send"]
    # A question WhatsApp refuses takes its error path and leaves no wait behind.
    refuse.add("Offers?")
    calls.clear()
    await env.client.execute_workflow(
        FlowWorkflow.run,
        FlowWorkflowInput(graph=g, contact_phone="919800000000", message="hi", source="text",
                          phone_number_id="1", message_id="wamid.in", received_at=None, contact_name="Asha"),
        id=str(uuid.uuid4()), task_queue="test")
    refuse.clear()
    assert calls == ["register", "send", "clear"]
    assert await answer({"id": "w3", "type": "text", "reply_type": None, "reply_id": None}) == [("template", "other")]
    WAIT_TIMEOUTS["30m"] = 2  # shared with the workflow (passed through its sandbox)
    assert await answer(None) == [("template", "no_reply")]
    # The message that started the run, redelivered, isn't its answer.
    assert await answer({"id": "wamid.in", "type": "text", "reply_type": None, "reply_id": None}) == [("template", "no_reply")]



async def saving(env):
    """Answers saved with save_as reach later steps as {{vars.<name>}}, and the run can be asked for them."""
    WAIT_TIMEOUTS["30m"] = 60
    ask = {"id": "q", "type": "send_question", "position": {"x": 0, "y": 0},
           "properties": {"text": "Your name?", "save_as": "name"}}
    size = {"id": "s", "type": "send_buttons", "position": {"x": 0, "y": 0}, "properties": {
        "body": "Size?", "save_as": "size", "buttons": [{"key": "k1", "title": "Large", "id": "large"}]}}
    g = flow(ask, size, text_node("d", "Done {{vars.name}}"), template_node("z", "no_reply"),
             edges=[("t", "out", "q"), ("q", "answered", "s"), ("q", "timeout", "z"), ("s", "k1", "d"), ("s", "other", "d")])

    async def start():
        wid = str(uuid.uuid4())
        handle = await env.client.start_workflow(
            FlowWorkflow.run,
            FlowWorkflowInput(graph=g, contact_phone="919800000000", message="hi there", source="text",
                              phone_number_id="1", message_id="wamid.in", received_at=None, contact_name="Asha"),
            id=wid, task_queue="test")
        return wid, handle

    async def until(ready):
        while not ready():
            await asyncio.sleep(0.05)

    async def at(wid, node_id):
        async def reached():
            while waiting_at.get(wid) != node_id:
                await asyncio.sleep(0.05)
        await asyncio.wait_for(reached(), 20)

    sent.clear()
    filled.clear()
    wid, handle = await start()
    await at(wid, "q")
    # The wait is registered just before the question goes out: wait for the send too.
    await asyncio.wait_for(until(lambda: "Your name?" in filled), 20)
    assert filled["Your name?"] == {"trigger.text": "hi there"}
    await handle.signal(FlowWorkflow.reply, {"id": "w1", "type": "text", "timestamp": "1800000000", "text": "Asha K", "fields": {}})
    await at(wid, "s")
    assert await handle.query(FlowWorkflow.variables) == {"name": "Asha K"}
    await handle.signal(FlowWorkflow.reply, {"id": "w2", "type": "interactive", "timestamp": "1800000001",
                                             "reply_type": "button_reply", "reply_id": "large", "text": "Large", "fields": {"id": "large"}})
    await handle.result()
    assert filled["Done {{vars.name}}"] == {"trigger.text": "hi there", "vars.name": "Asha K", "vars.size": "Large",
                                             "vars.size.id": "large"}

    # No reply: nothing is saved under that name.
    WAIT_TIMEOUTS["30m"] = 2
    sent.clear()
    wid, handle = await start()
    await handle.result()
    assert [x for x in sent if x[0] == "template"] == [("template", "no_reply")]
    assert await handle.query(FlowWorkflow.variables) == {}


async def templates(env):
    """Template steps: a quick reply follows its own port, a call permission answer its own, a refusal
    "Not sent", and a generated one-time password reaches later steps."""
    WAIT_TIMEOUTS["23h"] = 60
    offer = {"id": "q", "type": "send_template_message", "position": {"x": 0, "y": 0}, "properties": {
        "template_name": "plan_details", "language_code": "en", "wait_for_reply": True, "reply_timeout": "23h",
        "buttons": [{"index": 0, "type": "quick_reply", "label": "Start trial"},
                    {"index": 1, "type": "quick_reply", "label": "Talk to sales"}]}}
    call = {"id": "c", "type": "send_template_call_permission", "position": {"x": 0, "y": 0},
            "properties": {"template_name": "may_we_call", "language_code": "en", "reply_timeout": "23h"}}

    async def answer(g, message):
        sent.clear()
        wid = str(uuid.uuid4())
        handle = await env.client.start_workflow(
            FlowWorkflow.run,
            FlowWorkflowInput(graph=g, contact_phone="919800000000", message="hi", source="text",
                              phone_number_id="1", message_id="wamid.in", received_at=None, contact_name="Asha"),
            id=wid, task_queue="test")
        await asyncio.wait_for(waits.setdefault(wid, asyncio.Event()).wait(), 20)
        await handle.signal(FlowWorkflow.reply, message(wid) if callable(message) else message)
        await handle.result()
        return sent[1:]

    g = flow(offer, template_node("a", "trial"), template_node("b", "sales"), template_node("o", "other"), template_node("x", "not_sent"),
             edges=[("t", "out", "q"), ("q", "qr0", "a"), ("q", "qr1", "b"), ("q", "other", "o"), ("q", "error", "x")])
    def tap(port, sender="q"):
        # The payload this step's message carried (the run and the step that sent it).
        return lambda wid: {"id": f"w-{port}-{sender}", "type": "button", "timestamp": "1800000000", "text": "Talk to sales",
                            "fields": {"id": quick_reply_payload(f"{wid}:{sender}", port)}}
    assert await answer(g, tap("qr1")) == [("template", "sales")]
    assert await answer(g, tap("qr0")) == [("template", "trial")]
    # The same button on a message another step sent isn't this step's answer.
    assert await answer(g, tap("qr1", sender="elsewhere")) == [("template", "other")]
    assert await answer(g, {"id": "w3", "type": "text", "text": "how much?", "fields": {}}) == [("template", "other")]
    refuse.add("plan_details")
    assert await run_flow(env, g, 0) == [("template", "not_sent")]
    refuse.clear()

    g = flow(call, template_node("y", "allowed"), template_node("n", "declined"),
             edges=[("t", "out", "c"), ("c", "allowed", "y"), ("c", "declined", "n")])
    accept = {"id": "w4", "type": "interactive", "timestamp": "1800000000", "reply_type": "call_permission_reply",
              "reply_id": "accept", "text": "Allowed", "fields": {}}
    assert await answer(g, accept) == [("template", "allowed")]
    assert await answer(g, {**accept, "id": "w5", "reply_id": "reject"}) == [("template", "declined")]

    otp = {"id": "p", "type": "send_template_otp", "position": {"x": 0, "y": 0},
           "properties": {"template_name": "login_code", "language_code": "en", "code_length": "8"}}
    g = flow(otp, text_node("d", "Your code is {{vars.otp}}"), edges=[("t", "out", "p"), ("p", "out", "d")])
    filled.clear()
    assert [x[0] for x in await run_flow(env, g, 0)] == ["template", "send_text"]
    code = filled["login_code"]["code"]
    assert len(code) == 8 and code.isdigit() and filled["Your code is {{vars.otp}}"]["vars.otp"] == code


if __name__ == "__main__":
    asyncio.run(main())

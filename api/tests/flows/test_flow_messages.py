"""Offline: message steps' settings, problems and Cloud API payloads.
uv run python -m tests.flows.test_flow_messages"""
from app.utils.flow_media import webp_info
from app.utils.flow_messages import (
    MEDIA_REF,
    ContactInfo,
    build_message,
    classify_reply,
    quick_reply_payload,
    render,
    reply_of,
    saved_answer,
)
from app.utils.node_catalog import NODE_CATALOG
from app.schemas.flows import FlowGraph
from app.temporal.activities.send_session_message import SendSessionMessageInput


def media_ref(n: int) -> str:
    """A flow media library ID."""
    return f"00000000-0000-7000-8000-{n:012d}"


def problems(node_type, **props):
    return NODE_CATALOG[node_type].properties.model_validate(props).problems()


def variables():
    priya = ContactInfo(phone="919820000000", name="Priya Sharma")
    assert render("Hi {{contact.first_name}}!", priya) == "Hi Priya!"
    assert render("{{ contact.name }} · {{contact.phone}}", priya) == "Priya Sharma · +919820000000"
    # No name: the fallback after the |, else nothing. A name that is just the number isn't a name.
    nameless = ContactInfo(phone="919820000000", name="919820000000")
    assert render("Hi {{contact.first_name|there}}", nameless) == "Hi there"
    assert render("Hi {{contact.first_name}}", nameless) == "Hi"
    # {{1}} isn't one of ours and stays as typed.
    assert render("Code {{1}}", priya) == "Code {{1}}"
    assert problems("send_text", text="Hi {{contact.plan}}") == ["{{contact.plan}} isn't a variable you can use"]
    assert problems("send_text", text="Hi {{contact.first_name|there}}") == []
    # Saved answers are checked against the whole flow (saved_answers below).
    assert problems("send_text", text="{{vars.plan}} {{vars.plan.id}} {{trigger.text}}") == []
    assert problems("send_text", text="{{vars.a.b.c}}") == ["{{vars.a.b.c}} isn't a variable you can use"]
    # What the run knows so far fills in after the contact's own details.
    run = ContactInfo(phone="919820000000", variables={"trigger.text": "hi there", "vars.size": "Large", "vars.size.id": "large"})
    assert render("You said “{{trigger.text}}”: {{vars.size}} ({{vars.size.id}})", run) == "You said “hi there”: Large (large)"
    assert render("{{vars.colour|any colour}}", run) == "any colour"


def text():
    assert problems("send_text") == ["write the message"]
    assert problems("send_text", text="   ") == ["write the message"]
    kind, body = build_message("send_text", {"text": "See https://a.co", "preview_url": True}, ContactInfo("1"))
    assert (kind, body) == ("text", {"body": "See https://a.co", "preview_url": True})
    try:
        NODE_CATALOG["send_text"].properties.model_validate({"text": "x" * 4097})
        raise AssertionError("4,097 characters accepted")
    except ValueError:
        pass


def media():
    assert problems("send_image") == ["choose a file"]
    assert problems("send_image", media_id=media_ref(3)) == []
    assert problems("send_video", source="url") == ["add the file's link"]
    assert problems("send_video", source="url", url="http://x.com/a.mp4") == ["the link must be a public https:// address"]
    assert problems("send_video", source="url", url="https://cdn.x.com/a.mp4") == []
    c = ContactInfo("1", "Asha")
    assert build_message("send_image", {"media_id": media_ref(3), "caption": "For {{contact.first_name}}"}, c) == ("image", {MEDIA_REF: media_ref(3), "caption": "For Asha"})
    assert build_message("send_video", {"source": "url", "url": " https://x.co/v.mp4 "}, c) == ("video", {"link": "https://x.co/v.mp4"})
    assert build_message("send_document", {"media_id": media_ref(1), "filename": "prices.pdf"}, c) == ("document", {MEDIA_REF: media_ref(1), "filename": "prices.pdf"})
    assert build_message("send_audio", {"media_id": media_ref(1), "voice": True}, c) == ("audio", {MEDIA_REF: media_ref(1), "voice": True})
    # Audio and stickers take no caption: the settings don't even hold one.
    assert "caption" not in NODE_CATALOG["send_audio"].properties().model_dump()
    assert "caption" not in NODE_CATALOG["send_sticker"].properties().model_dump()
    assert build_message("send_sticker", {"media_id": media_ref(1)}, c) == ("sticker", {MEDIA_REF: media_ref(1)})


def location():
    assert problems("send_location") == ["add the latitude and longitude"]
    assert problems("send_location", latitude="91", longitude="72.8") == ["latitude must be a number between -90 and 90"]
    assert problems("send_location", latitude="19.05", longitude="abc") == ["longitude must be a number between -180 and 180"]
    assert problems("send_location", latitude="-33.86", longitude="151.2") == []
    assert build_message("send_location", {"latitude": "19.0596", "longitude": "72.8295", "name": "Acme"}, ContactInfo("1")) == \
        ("location", {"latitude": "19.0596", "longitude": "72.8295", "name": "Acme"})


def contacts():
    assert problems("send_contacts") == ["add a display name"]
    assert problems("send_contacts", contacts=[]) == ["add a contact"]
    assert problems("send_contacts", contacts=[{"name": "A", "phones": [{"phone": "123"}]}, {"name": ""}]) == [
        "contact 1: “123” isn't a full phone number with country code", "contact 2: add a display name"]
    assert problems("send_contacts", contacts=[{"name": "A", "birthday": "2026-02-30"}]) == ["birthday must be a real date"]
    card = {"name": "Acme Store Support", "phones": [{"phone": "+91 98200 00000", "type": "WORK"}, {"phone": "", "type": "CELL"},
            {"phone": "+1 650 555 1234", "type": "HOME", "on_whatsapp": False}], "emails": [{"email": "help@acme.store"}],
            "company": "Acme", "website": "https://acme.store", "addresses": [{"city": "Mumbai"}, {"street": " "}]}
    kind, body = build_message("send_contacts", {"contacts": [card]}, ContactInfo("1"))
    assert kind == "contacts"
    assert body == [{
        "name": {"formatted_name": "Acme Store Support", "first_name": "Acme", "last_name": "Store Support"},
        # wa_id makes WhatsApp show Message; without it, Invite to WhatsApp.
        "phones": [{"phone": "+919820000000", "type": "WORK", "wa_id": "919820000000"}, {"phone": "+16505551234", "type": "HOME"}],
        "emails": [{"email": "help@acme.store", "type": "WORK"}],
        "org": {"company": "Acme"},
        "urls": [{"url": "https://acme.store", "type": "WORK"}],
        "addresses": [{"city": "Mumbai", "type": "WORK"}],
    }]


def window_fallback():
    assert problems("send_text", text="hi", if_window_closed="template") == ["fallback template: choose a template"]
    assert problems("send_text", text="hi", if_window_closed="skip") == []


def graph():
    trigger = {"id": "t", "type": "keyword_trigger", "position": {"x": 0, "y": 0}, "properties": {"keywords": ["hi"]}}
    text = {"id": "a", "type": "send_text", "position": {"x": 0, "y": 0}, "properties": {"text": "Hello"}}
    sorry = {"id": "b", "type": "send_text", "position": {"x": 0, "y": 0}, "properties": {"text": "Sorry"}}
    g = FlowGraph.model_validate({"nodes": [trigger, text, sorry], "edges": [
        {"id": "1", "source": "t", "target": "a"}, {"id": "2", "source": "a", "source_port": "error", "target": "b"}]})
    assert g.problems() == []
    try:
        FlowGraph.model_validate({"nodes": [trigger, text], "edges": [{"id": "1", "source": "t", "source_port": "error", "target": "a"}]})
        raise AssertionError("trigger has no error port")
    except ValueError:
        pass


def webp():
    def vp8x(flags, w, h):
        return b"RIFF" + b"\0" * 4 + b"WEBPVP8X" + b"\0" * 4 + bytes([flags]) + b"\0" * 3 + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    assert webp_info(vp8x(0x02, 512, 512)) == (True, 512, 512)
    assert webp_info(vp8x(0x10, 512, 400)) == (False, 512, 400)
    lossy = b"RIFF" + b"\0" * 4 + b"WEBPVP8 " + b"\0" * 4 + b"\0\0\0\x9d\x01\x2a" + (512).to_bytes(2, "little") + (512).to_bytes(2, "little")
    assert webp_info(lossy) == (False, 512, 512)
    bits = 511 | (255 << 14)
    lossless = b"RIFF" + b"\0" * 4 + b"WEBPVP8L" + b"\0" * 4 + b"\x2f" + bits.to_bytes(4, "little") + b"\0" * 5
    assert webp_info(lossless) == (False, 512, 256)
    try:
        webp_info(b"\x89PNG" + b"\0" * 40)
        raise AssertionError("PNG accepted as a sticker")
    except ValueError:
        pass


def node(node_id, node_type, **props):
    return {"id": node_id, "type": node_type, "position": {"x": 0, "y": 0}, "properties": props}


def saved_answers():
    trigger = node("t", "keyword_trigger", keywords=["hi"])
    ask = node("q", "send_question", text="Your name?", save_as="name")
    thanks = node("a", "send_text", text="Thanks {{vars.name}}, size {{vars.size.id|M}}")
    g = FlowGraph.model_validate({"nodes": [trigger, ask, thanks], "edges": [
        {"id": "1", "source": "t", "target": "q"}, {"id": "2", "source": "q", "source_port": "answered", "target": "a"}]})
    assert g.saved_answers() == {"name"}
    assert [p["text"] for p in g.problems()] == ["No step saves an answer as “size”, so {{vars.size}} would always be empty"]
    # A step that doesn't wait saves nothing.
    buttons = node("b", "send_buttons", body="Size?", wait_for_reply=False, save_as="size")
    g = FlowGraph.model_validate({"nodes": [trigger, ask, thanks, buttons], "edges": [{"id": "1", "source": "t", "target": "q"}]})
    assert g.saved_answers() == {"name"}
    assert problems("send_question", text="Name?", save_as="Name") == [
        "an answer's name starts with a lower-case letter and has only lower-case letters, digits and _"]

    # The question always waits, and any reply is its answer.
    assert ports("send_question", wait_for_reply=False) == ("answered", "timeout", "error")
    assert problems("send_question") == ["write the question"]
    assert build_message("send_question", {"text": "Hi {{contact.first_name}}, your name?"}, ContactInfo("91", "Asha K")) == (
        "text", {"body": "Hi Asha, your name?", "preview_url": False})
    photo = reply_of({"type": "image", "image": {"id": "m", "caption": "this one"}})
    assert classify_reply("send_question", {}, photo) == "answered"

    # What a reply saves: the answer itself under "", then its parts.
    typed = reply_of({"type": "text", "text": {"body": "Asha"}})
    assert saved_answer(typed) == {"": "Asha"}
    assert saved_answer(photo) == {"": "this one"}
    tap = reply_of({"type": "interactive", "interactive": {"type": "button_reply", "button_reply": {"id": "large", "title": "Large"}}})
    assert saved_answer(tap) == {"": "Large", "id": "large"}
    row = reply_of({"type": "interactive", "interactive": {"type": "list_reply", "list_reply": {
        "id": "agent", "title": "Agent", "description": "Talk to a person"}}})
    assert saved_answer(row) == {"": "Agent", "id": "agent", "description": "Talk to a person"}
    quick = reply_of({"type": "button", "button": {"text": "Stop offers", "payload": "stop"}})
    assert saved_answer(quick) == {"": "Stop offers", "id": "stop"}
    pin = reply_of({"type": "location", "location": {"latitude": 19.07, "longitude": 72.87}})
    assert saved_answer(pin) == {"": "19.07, 72.87", "latitude": "19.07", "longitude": "72.87"}
    place = reply_of({"type": "location", "location": {"latitude": 1, "longitude": 2, "name": "Office", "address": "MG Road"}})
    assert saved_answer(place)[""] == "Office, MG Road"
    form = reply_of({"type": "interactive", "interactive": {"type": "nfm_reply", "nfm_reply": {"name": "flow", "response_json":
        '{"flow_token": "run-1", "Full Name": "Asha", "agree": true, "topics": ["a", "b"]}'}}})
    assert form["flow_token"] == "run-1"
    assert saved_answer(form) == {"": "full_name: Asha, agree: yes, topics: a, b", "full_name": "Asha", "agree": "yes", "topics": "a, b"}
    flow = {"flow_id": "1", "cta": "Open", "body": "x"}
    assert problems("send_flow", **flow, reply_fields=["full_name", "Email"]) == [
        "reply field names are the Flow's, in lower case (letters, digits, _)"]
    address = reply_of({"type": "interactive", "interactive": {"type": "nfm_reply", "nfm_reply": {"name": "address_message", "response_json":
        '{"values": {"name": "Asha", "house_number": "12", "address": "MG Road", "city": "Pune", "in_pin_code": "411001"}}'}}})
    assert saved_answer(address)[""] == "12, MG Road, Pune, 411001"
    assert saved_answer(address)["city"] == "Pune"
    assert reply_of({"type": "interactive", "interactive": {"type": "nfm_reply", "nfm_reply": {"name": "flow", "response_json": "nope"}}})["fields"] == {}


def ports(node_type, **props):
    return NODE_CATALOG[node_type].ports(props)


def buttons():
    asha = ContactInfo("919800000000", "Asha K")
    props = {"header": {"type": "text", "text": "Hi {{contact.first_name}}"}, "body": "Offers?", "footer": "Reply below",
             "buttons": [{"key": "k1", "title": "Yes", "id": "yes"}, {"key": "k2", "title": "No", "id": "no"}]}
    assert build_message("send_buttons", props, asha) == ("interactive", {
        "type": "button", "header": {"type": "text", "text": "Hi Asha"}, "body": {"text": "Offers?"}, "footer": {"text": "Reply below"},
        "action": {"buttons": [{"type": "reply", "reply": {"id": "yes", "title": "Yes"}}, {"type": "reply", "reply": {"id": "no", "title": "No"}}]}})
    # Waiting: one port per button, then other, timeout and error. Not waiting: out and error.
    assert ports("send_buttons", **props) == ("k1", "k2", "other", "timeout", "error")
    assert ports("send_buttons", **props, wait_for_reply=False) == ("out", "error")
    # A file header is a placeholder the activity swaps for a Meta media ID.
    _, body = build_message("send_buttons", {**props, "header": {"type": "image", "media_id": media_ref(7)}}, asha)
    assert body["header"] == {"type": "image", "image": {MEDIA_REF: media_ref(7)}}
    dupes = {**props, "buttons": [{"key": "a", "title": "Yes", "id": "x"}, {"key": "b", "title": "yes", "id": "x"}]}
    assert problems("send_buttons", **dupes) == ["each button title must be different", "each reply ID must be different"]
    assert problems("send_buttons", buttons=[]) == ["write the message", "add at least one button"]
    try:
        NODE_CATALOG["send_buttons"].properties.model_validate({"buttons": [{"key": str(i)} for i in range(4)]})
        raise AssertionError("4 buttons accepted")
    except ValueError:
        pass
    # Replies: a tapped button's ID picks its port; anything else is "other".
    tap = reply_of({"id": "w", "type": "interactive", "interactive": {"type": "button_reply", "button_reply": {"id": "no", "title": "No"}}})
    assert classify_reply("send_buttons", props, tap) == "k2"
    assert classify_reply("send_buttons", props, reply_of({"type": "text", "text": {"body": "no"}})) == "other"


def lists():
    rows = [{"key": "r1", "section": "Orders", "title": "Track", "description": "Live status", "id": "track"},
            {"key": "r2", "section": "Orders", "title": "Return", "id": "return"},
            {"key": "r3", "section": "Other", "title": "Agent", "id": "agent"}]
    _, body = build_message("send_list", {"body": "Pick one", "button": "Options", "rows": rows}, ContactInfo("1"))
    assert body["action"] == {"button": "Options", "sections": [
        {"title": "Orders", "rows": [{"id": "track", "title": "Track", "description": "Live status"}, {"id": "return", "title": "Return"}]},
        {"title": "Other", "rows": [{"id": "agent", "title": "Agent"}]}]}
    # One unnamed section takes the menu button's text as its (required) title.
    _, body = build_message("send_list", {"body": "x", "button": "Menu", "rows": [{"key": "a", "title": "A", "id": "a"}]}, ContactInfo("1"))
    assert body["action"]["sections"][0]["title"] == "Menu"
    mixed = [{"key": "a", "section": "S", "title": "A", "id": "a"}, {"key": "b", "title": "B", "id": "b"}]
    assert problems("send_list", body="x", button="M", rows=mixed) == ["with more than one section, every row needs a section name"]
    pick = reply_of({"type": "interactive", "interactive": {"type": "list_reply", "list_reply": {"id": "agent", "title": "Agent"}}})
    assert classify_reply("send_list", {"rows": rows}, pick) == "r3"


def others():
    c = ContactInfo("919800000000", "Asha K")
    _, body = build_message("send_cta_url", {"body": "Shop", "label": "Go", "url": "https://a.co/?n={{contact.name}}"}, c)
    assert body["action"] == {"name": "cta_url", "parameters": {"display_text": "Go", "url": "https://a.co/?n=Asha%20K"}}
    assert problems("send_cta_url", body="x", label="Go", url="ftp://x") == ["the link must be a public https:// address"]
    # CTA media headers are links only.
    assert problems("send_cta_url", body="x", label="Go", url="https://a.co", header={"type": "image", "source": "file", "media_id": media_ref(1)}) == \
        ["header: add the image link"]
    assert build_message("send_location_request", {"body": "Where?"}, c)[1] == {
        "type": "location_request_message", "body": {"text": "Where?"}, "action": {"name": "send_location"}}
    assert classify_reply("send_location_request", {}, reply_of({"type": "location", "location": {"latitude": 1, "longitude": 2}})) == "shared"
    assert ports("send_location_request") == ("shared", "other", "timeout", "error")

    flow = {"flow_id": "123", "cta": "Book", "body": "Pick a time", "screen": "WELCOME",
            "prefill": [{"field": "name", "value": "{{contact.first_name}}"}]}
    params = build_message("send_flow", flow, c, flow_token="run-1")[1]["action"]["parameters"]
    assert params == {"flow_message_version": "3", "flow_token": "run-1", "flow_id": "123", "flow_cta": "Book", "mode": "published",
                      "flow_action": "navigate", "flow_action_payload": {"screen": "WELCOME", "data": {"name": "Asha"}}}
    assert problems("send_flow", **{**flow, "screen": ""}) == ["name the screen to prefill"]
    done = reply_of({"type": "interactive", "interactive": {"type": "nfm_reply", "nfm_reply": {"name": "flow", "response_json": '{"flow_token": "run-1"}'}}})
    assert classify_reply("send_flow", flow, done, flow_token="run-1") == "submitted"
    assert classify_reply("send_flow", flow, done, flow_token="run-2") == "other"

    cards = [{"key": "a", "media_url": "https://x.co/a.jpg", "button_label": "Shop", "url": "https://x.co/a"},
             {"key": "b", "media_type": "video", "media_url": "https://x.co/b.mp4", "text": "New", "button_label": "Shop", "url": "https://x.co/b"}]
    body = build_message("send_media_carousel", {"body": "New in", "cards": cards}, c)[1]
    assert body["type"] == "carousel" and len(body["action"]["cards"]) == 2
    assert body["action"]["cards"][1] == {"card_index": 1, "type": "cta_url", "header": {"type": "video", "video": {"link": "https://x.co/b.mp4"}},
                                          "body": {"text": "New"}, "action": {"name": "cta_url", "parameters": {"display_text": "Shop", "url": "https://x.co/b"}}}
    assert problems("send_media_carousel", body="x", cards=cards[:1]) == ["add at least two cards"]

    sku = [{"retailer_id": "SKU1", "name": "Kurta"}, {"retailer_id": "SKU2", "name": "Saree"}]
    assert build_message("send_product", {"catalog_id": "9", "product": sku[0]}, c)[1] == {
        "type": "product", "action": {"catalog_id": "9", "product_retailer_id": "SKU1"}}
    assert problems("send_product") == ["choose a catalog", "choose a product"]
    many = [{"retailer_id": f"S{i}"} for i in range(31)]
    assert "31 products: the limit is 30" in problems("send_product_list", catalog_id="9", header_text="H", body="B",
                                                       sections=[{"key": "s", "title": "A", "products": many[:20]},
                                                                 {"key": "t", "title": "B", "products": many[20:]}])
    assert build_message("send_catalog", {"body": "Browse"}, c)[1] == {"type": "catalog_message", "body": {"text": "Browse"}, "action": {"name": "catalog_message"}}
    carousel = build_message("send_product_carousel", {"catalog_id": "9", "body": "Loved", "products": sku}, c)[1]
    assert carousel["action"]["cards"][1] == {"card_index": 1, "type": "product", "action": {"product_retailer_id": "SKU2", "catalog_id": "9"}}
    assert problems("send_product_carousel", catalog_id="9", body="x", products=sku[:1]) == ["pick at least two products"]

    address = build_message("send_address_request", {"body": "Where to?"}, c)[1]
    assert address["action"] == {"name": "address_message", "parameters": {"country": "IN", "values": {"name": "Asha K", "phone_number": "919800000000"}}}
    filled = reply_of({"type": "interactive", "interactive": {"type": "nfm_reply", "nfm_reply": {"name": "address_message", "response_json": "{}"}}})
    assert classify_reply("send_address_request", {}, filled) == "submitted"


def send_errors():
    """Only what never reached Meta is retried; a refusal or a lost answer takes the error path. The
    inbox copy is queued with the send's callback data and settled with how it ended."""
    import asyncio
    import dataclasses
    from unittest.mock import AsyncMock, patch

    from temporalio.common import RetryPolicy
    from temporalio.exceptions import ApplicationError
    from temporalio.testing import ActivityEnvironment

    from app.core.whatsapp_client import MetaApiError, WhatsApp
    from app.temporal.activities import send_session_message as activity

    step = SendSessionMessageInput(phone_number_id="1", to="2", node_type="send_text", properties={"text": "hi"})
    inbox = []

    async def fake_inbox(work, *args, **kwargs):
        inbox.append((work.__name__, args[1] if work.__name__ == "settle_sent" else None))
        return "inbox:v1:c:m" if work.__name__ == "queue_sent" else None

    def run(attempt=1):
        env = ActivityEnvironment()
        env.info = dataclasses.replace(env.info, attempt=attempt, retry_policy=RetryPolicy(maximum_attempts=3))
        inbox.clear()
        return asyncio.run(env.run(activity.send_session_message, step))

    cases = {"retried": MetaApiError(502, {}, retryable=True),
             "Unknown": MetaApiError(504, {}, retryable=False, maybe_sent=True),
             "Refused": MetaApiError(400, {"error": {"code": 131026}})}
    settled = {"retried": [], "Unknown": [("settle_sent", "UNKNOWN")], "Refused": [("settle_sent", "FAILED")]}
    with patch.object(activity, "reload_into_settings", AsyncMock()), patch.object(activity, "_inbox", fake_inbox):
        with patch.object(WhatsApp, "send", AsyncMock(return_value={"messages": [{"id": "wamid.1"}]})) as send:
            assert run() == "wamid.1"
            assert send.call_args.kwargs["callback_data"] == "inbox:v1:c:m"
            assert inbox == [("queue_sent", None), ("settle_sent", "ACCEPTED")]
        for expected, error in cases.items():
            with patch.object(WhatsApp, "send", AsyncMock(side_effect=error)):
                try:
                    run()
                except ApplicationError as raised:
                    assert raised.type == expected and raised.non_retryable, expected
                except MetaApiError:
                    assert expected == "retried"
                else:
                    raise AssertionError(expected)
                assert inbox == [("queue_sent", None), *settled[expected]], (expected, inbox)
        # The last retry gives up, so the thread shows it failed rather than queued.
        with patch.object(WhatsApp, "send", AsyncMock(side_effect=cases["retried"])):
            try:
                run(attempt=3)
            except MetaApiError:
                pass
            assert inbox == [("queue_sent", None), ("settle_sent", "FAILED")]

    async def broken(session):
        raise RuntimeError("database down")
    assert asyncio.run(activity._inbox(broken)) is None  # the send goes on without its inbox copy


def wait_routing():
    """The webhook hands a reply to the waiting run its Flow names, else the newest; a run that has
    ended loses its row, but a Temporal outage doesn't remove anyone's wait."""
    import asyncio
    import json

    from temporalio.service import RPCError, RPCStatusCode

    from app.services import flow_trigger as trigger

    class Wait:
        def __init__(self, workflow_id):
            self.workflow_id, self.node_id = workflow_id, "step"

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def all(self):
            return list(self.rows)

        def first(self):
            return self.rows[0] if self.rows else None

    class Session:
        def __init__(self, *ids):
            self.rows, self.deleted = [Wait(i) for i in ids], []  # newest first, as queried

        async def exec(self, query):
            return Rows(self.rows)

        async def delete(self, wait):
            self.deleted.append(wait.workflow_id)

        async def commit(self):
            pass

    class Client:
        def __init__(self, **errors):
            self.errors, self.signalled = errors, []

        def get_workflow_handle(self, workflow_id):
            client = self

            class Handle:
                async def signal(self, signal, reply):
                    if workflow_id in client.errors:
                        raise RPCError("signal failed", client.errors[workflow_id], b"")
                    client.signalled.append(workflow_id)
            return Handle()

    def answer(session, client, message):
        return asyncio.run(trigger._answer_wait(session, client, "1", message))

    text = {"id": "w1", "from": "919800000000", "type": "text", "text": {"body": "hi"}}
    submit = {"id": "w2", "from": "919800000000", "type": "interactive", "interactive": {
        "type": "nfm_reply", "nfm_reply": {"name": "flow", "response_json": json.dumps({"flow_token": "older"})}}}
    client = Client()
    assert answer(Session("newest", "older"), client, text) and client.signalled == ["newest"]
    client = Client()
    assert answer(Session("newest", "older"), client, submit) and client.signalled == ["older"]
    # A template's quick reply goes to the run whose step sent it.
    tap = {"id": "w3", "from": "919800000000", "type": "button", "button": {"text": "Yes", "payload": quick_reply_payload("older:step", "qr0")}}
    client = Client()
    assert answer(Session("newest", "older"), client, tap) and client.signalled == ["older"]
    session, client = Session("newest", "older"), Client(newest=RPCStatusCode.NOT_FOUND)
    assert answer(session, client, text) and client.signalled == ["older"] and session.deleted == ["newest"]
    assert not answer(Session(), Client(), text)
    session = Session("newest")
    try:
        answer(session, Client(newest=RPCStatusCode.UNAVAILABLE), text)
        raise AssertionError("a Temporal outage should not be swallowed")
    except RPCError:
        pass
    assert session.deleted == []


def templates():
    """Template steps send only the values the approved template takes, filled per contact."""
    priya = ContactInfo("919820000000", "Priya Sharma", {"vars.order": "A/12"})

    def send(node_type="send_template_message", **props):
        kind, template = build_message(node_type, {"template_name": "t", "language_code": "en", **props}, priya, flow_token="run:s")
        assert kind == "template" and template["name"] == "t" and template["language"] == {"code": "en"}
        return template["components"]

    # Steps saved before per-part values kept ready-made body parameters; they read as values.
    old = {"template_name": "t", "language_code": "en", "components": [{"type": "body", "parameters": [
        {"type": "text", "text": "Asha", "parameter_name": "name"}]}]}
    assert NODE_CATALOG["send_template_message"].properties.model_validate(old).body[0].model_dump() == {"token": "name", "value": "Asha"}
    # Old steps had no length limit on values, and still load.
    long = {**old, "components": [{"type": "body", "parameters": [{"type": "text", "text": "x" * 3000}]}]}
    assert NODE_CATALOG["send_template_message"].properties.model_validate(long).body[0].value == "x" * 3000
    assert send(**{k: v for k, v in old.items() if k != "template_name"}) == [
        {"type": "body", "parameters": [{"type": "text", "text": "Asha", "parameter_name": "name"}]}]

    # Standard: a PDF header from a link, numbered body values, a quick reply and a link ending.
    assert send(header_media={"format": "document", "source": "url", "url": "https://a.co/{{vars.order}}.pdf", "filename": "Plans.pdf"},
                body=[{"token": "1", "value": "{{contact.first_name}}"}],
                buttons=[{"index": 0, "type": "quick_reply", "label": "Call me"}, {"index": 1, "type": "url", "label": "Track", "value": "{{vars.order}}"}]) == [
        {"type": "header", "parameters": [{"type": "document", "document": {"link": "https://a.co/A/12.pdf", "filename": "Plans.pdf"}}]},
        {"type": "body", "parameters": [{"type": "text", "text": "Priya"}]},
        {"type": "button", "sub_type": "quick_reply", "index": "0", "parameters": [{"type": "payload", "payload": quick_reply_payload("run:s", "qr0")}]},
        # A link ending is URL-encoded, so a value can't break the link.
        {"type": "button", "sub_type": "url", "index": "1", "parameters": [{"type": "text", "text": "A%2F12"}]}]
    # A library file is uploaded by the send activity, a place is sent as typed.
    assert send(header_media={"format": "image", "source": "file", "media_id": media_ref(7)})[0]["parameters"][0] == {"type": "image", "image": {MEDIA_REF: media_ref(7)}}
    assert send(header_location={"latitude": "12.97", "longitude": "77.64", "name": "Acme", "address": ""})[0] == {
        "type": "header", "parameters": [{"type": "location", "location": {"latitude": "12.97", "longitude": "77.64", "name": "Acme"}}]}

    # Coupon and limited-time offer: the code to copy, and when the offer ends.
    coupon = send(buttons=[{"index": 1, "type": "copy_code", "value": "WELCOME10"}])
    assert coupon == [{"type": "button", "sub_type": "copy_code", "index": "1", "parameters": [{"type": "coupon_code", "coupon_code": "WELCOME10"}]}]
    ends = "2026-10-31T18:29:59+00:00"
    offer = send(template_type="LIMITED_TIME_OFFER", offer_ends="date", offer_ends_at=ends)
    assert offer == [{"type": "limited_time_offer", "parameters": [{"type": "limited_time_offer", "limited_time_offer": {
        "expiration_time_ms": 1793471399000}}]}]
    assert problems("send_template_offer", template_name="t", language_code="en", offer_ends="date", offer_ends_at="31 Oct") == [
        "choose when the offer ends"]

    # Media carousel: each card's own file, text and link ending, in order.
    card = {"format": "image", "media_url": "https://a.co/1.jpg", "body": [{"token": "1", "value": "Kurta"}],
            "buttons": [{"index": 0, "type": "url", "label": "Shop", "value": "sku1"}, {"index": 1, "type": "quick_reply", "label": "Later"}]}
    cards = send(template_type="CAROUSEL", body=[{"token": "1", "value": "Priya"}], cards=[card, {**card, "media_url": "https://a.co/2.jpg"}])
    assert cards[1]["type"] == "carousel" and [c["card_index"] for c in cards[1]["cards"]] == [0, 1]
    assert cards[1]["cards"][1]["components"] == [
        {"type": "header", "parameters": [{"type": "image", "image": {"link": "https://a.co/2.jpg"}}]},
        {"type": "body", "parameters": [{"type": "text", "text": "Kurta"}]},
        {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": "sku1"}]},
        {"type": "button", "sub_type": "quick_reply", "index": "1", "parameters": [{"type": "payload", "payload": quick_reply_payload("run:s", "qr1")}]}]
    # Every card has the same buttons, so a card's quick reply is one port for all of them.
    assert ports("send_template_carousel", wait_for_reply=True, cards=[card, card]) == ("qr1", "other", "timeout", "error")
    assert ports("send_template_carousel", wait_for_reply=False, cards=[card, card]) == ("out", "error")

    # Catalog and product templates.
    kurta, jutti = {"retailer_id": "K1", "name": "Kurta"}, {"retailer_id": "J1", "name": "Juttis"}
    assert send(template_type="CATALOG", thumbnail=kurta) == [{"type": "button", "sub_type": "CATALOG", "index": "0", "parameters": [
        {"type": "action", "action": {"thumbnail_product_retailer_id": "K1"}}]}]
    assert send(template_type="CATALOG") == []
    mpm = send(template_type="MPM", catalog_id="c1", sections=[{"key": "s1", "title": "New in", "products": [jutti, kurta]}])
    assert mpm == [{"type": "button", "sub_type": "mpm", "index": "0", "parameters": [{"type": "action", "action": {
        "thumbnail_product_retailer_id": "J1", "sections": [{"title": "New in", "product_items": [
            {"product_retailer_id": "J1"}, {"product_retailer_id": "K1"}]}]}}]}]
    assert send(template_type="SPM", catalog_id="c1", product=kurta) == [{"type": "header", "parameters": [
        {"type": "product", "product": {"product_retailer_id": "K1", "catalog_id": "c1"}}]}]
    products = send(template_type="CAROUSEL", catalog_id="c1", cards=[{"format": "product", "product": kurta}, {"format": "product", "product": jutti}])
    assert products[0]["cards"][0]["components"] == [{"type": "header", "parameters": [
        {"type": "product", "product": {"product_retailer_id": "K1", "catalog_id": "c1"}}]}]
    assert problems("send_template_products", template_name="t", language_code="en", template_type="SPM") == [
        "choose a catalog", "choose a product"]

    # One-time password: the code is the body and the button's value.
    code = send("send_template_otp", template_type="AUTHENTICATION", code="{{vars.order}}")
    assert code == [{"type": "body", "parameters": [{"type": "text", "text": "A/12"}]},
                    {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": "A/12"}]}]
    assert problems("send_template_otp", template_name="t", language_code="en", code_source="variable") == ["add the code"]
    assert problems("send_template_otp", template_name="t", language_code="en", code_source="variable", code="1234567890123456") == [
        "the code can be at most 15 characters"]
    assert ports("send_template_otp") == ("out", "error")

    # What still has to be filled in before going live.
    assert problems("send_template_message") == ["choose a template"]
    assert problems("send_template_message", template_name="t", language_code="en", body=[{"token": "1", "value": " "}],
                    header_media={"format": "video", "source": "file"},
                    buttons=[{"index": 0, "type": "url", "label": "Track"}, {"index": 1, "type": "copy_code", "value": "WAY_TOO_LONG_CODE"}]) == [
        "fill in every template variable", "choose the header video", "add the link ending for “Track”", "the code can be at most 15 characters"]
    assert problems("send_template_message", template_name="t", language_code="en", body=[{"token": "1", "value": "{{contact.plan}}"}]) == [
        "{{contact.plan}} isn't a variable you can use"]

    # Replies: a quick reply's payload names the step that sent it; call permission answers.
    quick = {"template_name": "t", "language_code": "en", "wait_for_reply": True,
             "buttons": [{"index": 0, "type": "quick_reply", "label": "Yes"}, {"index": 2, "type": "quick_reply", "label": "Stop offers"}]}
    assert ports("send_template_message", **quick) == ("qr0", "qr2", "other", "timeout", "error")
    def tapped(payload):
        return classify_reply("send_template_message", quick, reply_of({"type": "button", "button": {"text": "Yes", "payload": payload}}),
                              flow_token="run:s")
    assert quick_reply_payload("run:s", "qr2") != quick_reply_payload("run:other", "qr2")
    assert tapped(quick_reply_payload("run:s", "qr2")) == "qr2"
    # Another step's message with the same buttons, or a payload we didn't send.
    assert tapped(quick_reply_payload("run:other", "qr0")) == "other"
    assert tapped("Yes") == "other"
    assert classify_reply("send_template_message", quick, reply_of({"type": "text", "text": {"body": "Yes"}})) == "other"
    allowed = reply_of({"type": "interactive", "interactive": {"type": "call_permission_reply", "call_permission_reply": {
        "response": "accept", "is_permanent": False}}})
    assert saved_answer(allowed) == {"": "Allowed"}
    assert classify_reply("send_template_call_permission", {}, allowed) == "allowed"
    assert ports("send_template_call_permission") == ("allowed", "declined", "other", "timeout", "error")
    assert ports("send_template_call_permission", wait_for_reply=False) == ("out", "error")

    # A generated code counts as a saved answer, so later steps may use {{vars.otp}}.
    otp = node("p", "send_template_otp", template_name="t", language_code="en")
    thanks = node("a", "send_text", text="Code {{vars.otp}}")
    g = FlowGraph.model_validate({"nodes": [node("t", "keyword_trigger", keywords=["hi"]), otp, thanks],
                                  "edges": [{"id": "1", "source": "t", "target": "p"}]})
    assert g.saved_answers() == {"otp"}


def next_step():
    """One way on per step: right away, after a pause, or (steps that wait) when they reply."""
    def model(node_type, **props):
        return NODE_CATALOG[node_type].properties.model_validate(props)

    assert model("send_text", text="Hi").pause is None
    two_hours = model("send_text", text="Hi", pause={"amount": 2, "unit": "hours"})
    assert two_hours.pause.seconds() == 7200 and two_hours.problems() == []
    # A pause doesn't change the step's paths.
    assert ports("send_text", text="Hi", pause={"amount": 2, "unit": "hours"}) == ("out", "error")
    assert problems("send_text", text="Hi", pause={"amount": 0, "unit": "minutes"}) == ["a pause is between 1 minute and 30 days"]
    assert problems("send_text", text="Hi", pause={"amount": 31, "unit": "days"}) == ["a pause is between 1 minute and 30 days"]
    assert problems("send_text", text="Hi", pause={"amount": 30, "unit": "days"}) == []
    # A step that waits for the reply keeps no pause; off, it may pause.
    buttons = {"body": "Offers?", "buttons": [{"key": "k1", "title": "Yes", "id": "yes"}]}
    assert model("send_buttons", **buttons, pause={"amount": 1, "unit": "hours"}).pause is None
    assert model("send_buttons", **buttons, wait_for_reply=False, pause={"amount": 1, "unit": "hours"}).pause.seconds() == 3600
    assert model("send_question", text="Size?", pause={"amount": 1, "unit": "hours"}).pause is None
    # Templates: one that waits on its quick replies has no pause; one with nothing to wait on keeps it.
    quick = {"template_name": "t", "language_code": "en", "buttons": [{"index": 0, "type": "quick_reply", "label": "Yes"}]}
    assert model("send_template_message", **quick, wait_for_reply=True, pause={"amount": 1, "unit": "days"}).pause is None
    assert model("send_template_message", template_name="t", language_code="en", wait_for_reply=True,
                 pause={"amount": 1, "unit": "days"}).pause.seconds() == 86400
    assert problems("send_template_otp", template_name="t", language_code="en", pause={"amount": 0, "unit": "hours"}) == [
        "a pause is between 1 minute and 30 days"]
    # The trigger can pause before the first step too.
    assert problems("keyword_trigger", keywords=["hi"], pause={"amount": 10, "unit": "minutes"}) == []
    assert problems("keyword_trigger", keywords=["hi"], pause={"amount": 0, "unit": "minutes"}) == [
        "a pause is between 1 minute and 30 days"]


def run():
    next_step()
    templates()
    variables()
    text()
    media()
    location()
    contacts()
    window_fallback()
    graph()
    webp()
    buttons()
    lists()
    others()
    send_errors()
    saved_answers()
    wait_routing()
    print("ok")


if __name__ == "__main__":
    run()

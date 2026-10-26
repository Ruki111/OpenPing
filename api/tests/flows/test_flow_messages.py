"""Offline: message steps' settings, problems and Cloud API payloads.
uv run python -m tests.flows.test_flow_messages"""
from modules.flow_workflow.media import webp_info
from modules.flow_workflow.messages import (MEDIA_REF, ContactInfo, build_message, classify_reply, render, reply_of,
                                           saved_answer)
from modules.flow_workflow.node_catalog import NODE_CATALOG
from modules.flow_workflow.schemas import FlowGraph
from modules.temporal.activities.send_session_message import SendSessionMessageInput, _graph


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
    assert problems("send_image", media_id=3) == []
    assert problems("send_video", source="url") == ["add the file's link"]
    assert problems("send_video", source="url", url="http://x.com/a.mp4") == ["the link must be a public https:// address"]
    assert problems("send_video", source="url", url="https://cdn.x.com/a.mp4") == []
    c = ContactInfo("1", "Asha")
    assert build_message("send_image", {"media_id": 3, "caption": "For {{contact.first_name}}"}, c) == ("image", {MEDIA_REF: 3, "caption": "For Asha"})
    assert build_message("send_video", {"source": "url", "url": " https://x.co/v.mp4 "}, c) == ("video", {"link": "https://x.co/v.mp4"})
    assert build_message("send_document", {"media_id": 1, "filename": "prices.pdf"}, c) == ("document", {MEDIA_REF: 1, "filename": "prices.pdf"})
    assert build_message("send_audio", {"media_id": 1, "voice": True}, c) == ("audio", {MEDIA_REF: 1, "voice": True})
    # Audio and stickers take no caption: the settings don't even hold one.
    assert "caption" not in NODE_CATALOG["send_audio"].properties().model_dump()
    assert "caption" not in NODE_CATALOG["send_sticker"].properties().model_dump()
    assert build_message("send_sticker", {"media_id": 1}, c) == ("sticker", {MEDIA_REF: 1})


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
    _, body = build_message("send_buttons", {**props, "header": {"type": "image", "media_id": 7}}, asha)
    assert body["header"] == {"type": "image", "image": {MEDIA_REF: 7}}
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
    assert problems("send_cta_url", body="x", label="Go", url="https://a.co", header={"type": "image", "source": "file", "media_id": 1}) == \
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


def upload_form():
    """A media upload's form fields go to httpx as `data=`, alongside the step's own `data`."""
    import asyncio
    import httpx

    sent = {}

    class Client:
        async def post(self, url, **kwargs):
            sent.update(kwargs)
            return httpx.Response(200, json={"id": "m1"})

    step = SendSessionMessageInput(phone_number_id="1", to="2", node_type="send_sticker", properties={})
    form = {"messaging_product": "whatsapp", "type": "image/webp"}
    assert asyncio.run(_graph(Client(), step, "media", data=form, files={})) == {"id": "m1"}
    assert sent["data"] == form


def wait_routing():
    """The webhook hands a reply to the waiting run its Flow names, else the newest; a run that has
    ended loses its row, but a Temporal outage doesn't remove anyone's wait."""
    import asyncio
    import json

    from temporalio.service import RPCError, RPCStatusCode

    from modules.flow_workflow import trigger

    class Wait:
        def __init__(self, workflow_id):
            self.workflow_id = workflow_id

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


def run():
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
    upload_form()
    saved_answers()
    wait_routing()
    print("ok")


if __name__ == "__main__":
    run()

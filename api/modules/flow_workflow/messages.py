"""Turns a message step's saved properties into the Cloud API message object for one contact,
and sorts the contact's reply to a waiting step into the port the run follows. Pure, so the
activity stays thin and this is testable offline.

A library file comes back as {MEDIA_REF: <flow media id>} where Meta wants {"id": ...}; the
activity uploads the file and swaps in the Meta media ID. Links are left as they are."""

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote

from modules.flow_workflow.node_catalog import MEDIA_NODES, NODE_CATALOG, OFFER_ENDS, VARIABLE

MEDIA_REF = "__flow_media_id__"


@dataclass
class ContactInfo:
    """Who a message goes to, and what the run knows so far: {{trigger.text}} and the answers
    steps saved ({{vars.<name>}}), keyed by their full variable names."""

    phone: str
    name: str = ""
    variables: dict[str, str] = field(default_factory=dict)

    def value(self, variable: str) -> str:
        # A contact WhatsApp gave no name is stored under its number; that isn't a name.
        name = "" if re.sub(r"\D", "", self.name) == self.phone else self.name.strip()
        return {
            "contact.name": name,
            "contact.first_name": name.split()[0] if name else "",
            "contact.phone": f"+{self.phone}" if self.phone else "",
        }.get(variable) or self.variables.get(variable, "")


def render(text: str, contact: ContactInfo, *, url: bool = False) -> str:
    """Fills {{variables}}. In a link the values are URL-encoded, so a name can't break it."""
    def fill(m):
        value = contact.value(m.group(1)) or (m.group(2) or "").strip()
        return quote(value, safe="") if url else value
    return VARIABLE.sub(fill, text).strip()


def _first_last(name: str) -> dict:
    # Meta wants formatted_name plus at least one name part.
    first, _, last = name.strip().partition(" ")
    return {"formatted_name": name.strip(), "first_name": first, **({"last_name": last.strip()} if last.strip() else {})}


def _contact_card(card: dict) -> dict:
    out: dict = {"name": _first_last(card["name"])}
    phones = []
    for p in card.get("phones", []):
        digits = re.sub(r"\D", "", p["phone"])
        if digits:
            phones.append({"phone": f"+{digits}", "type": p["type"], **({"wa_id": digits} if p["on_whatsapp"] else {})})
    if phones:
        out["phones"] = phones
    emails = [{"email": e["email"].strip(), "type": e["type"]} for e in card.get("emails", []) if e["email"].strip()]
    if emails:
        out["emails"] = emails
    org = {k: card[k].strip() for k in ("company", "title") if card.get(k, "").strip()}
    if org:
        out["org"] = org
    if card.get("website", "").strip():
        out["urls"] = [{"url": card["website"].strip(), "type": "WORK"}]
    addresses = [{k: v.strip() for k, v in a.items() if v.strip()} for a in card.get("addresses", [])]
    addresses = [a for a in addresses if set(a) - {"type"}]
    if addresses:
        out["addresses"] = addresses
    if card.get("birthday"):
        out["birthday"] = card["birthday"]
    return out


def build_message(node_type: str, props: dict, contact: ContactInfo, *, flow_token: str = "") -> tuple[str, dict]:
    """(type, object) for the messages endpoint, e.g. ("text", {"body": ..., "preview_url": ...}).
    flow_token identifies the run in a WhatsApp Flow's reply."""
    props = NODE_CATALOG[node_type].properties.model_validate(props).model_dump()
    if NODE_CATALOG[node_type].group == "templates":
        return "template", template_message(props, contact, flow_token)
    if node_type in INTERACTIVE:
        return "interactive", INTERACTIVE[node_type](props, contact, flow_token)
    if node_type == "send_text":
        return "text", {"body": render(props["text"], contact), "preview_url": props["preview_url"]}
    if node_type == "send_question":
        return "text", {"body": render(props["text"], contact), "preview_url": False}
    if node_type in MEDIA_NODES:
        kind = MEDIA_NODES[node_type]
        media: dict = {"link": props["url"].strip()} if props["source"] == "url" else {MEDIA_REF: props["media_id"]}
        caption = render(props.get("caption", ""), contact)
        if caption:
            media["caption"] = caption
        if props.get("filename", "").strip():
            media["filename"] = props["filename"].strip()
        if props.get("voice"):
            media["voice"] = True
        return kind, media
    if node_type == "send_location":
        location = {"latitude": props["latitude"].strip(), "longitude": props["longitude"].strip()}
        for key in ("name", "address"):
            if props[key].strip():
                location[key] = props[key].strip()
        return "location", location
    if node_type == "send_contacts":
        return "contacts", [_contact_card(c) for c in props["contacts"]]
    raise ValueError(f"{node_type!r} is not a message step")


# ---- Interactive messages ----

def _text(value: str, contact: ContactInfo) -> dict | None:
    value = render(value, contact)
    return {"text": value} if value else None


def _frame(kind: str, props: dict, contact: ContactInfo, action: dict, *, header: dict | None = None) -> dict:
    """An interactive object: type, optional header, body, optional footer and the action."""
    out: dict = {"type": kind}
    if header:
        out["header"] = header
    if body := _text(props.get("body", ""), contact):
        out["body"] = body
    if footer := _text(props.get("footer", ""), contact):
        out["footer"] = footer
    out["action"] = action
    return out


def _text_header(text: str, contact: ContactInfo) -> dict | None:
    text = render(text, contact)
    return {"type": "text", "text": text} if text else None


def _header(h: dict, contact: ContactInfo) -> dict | None:
    if h["type"] == "none":
        return None
    if h["type"] == "text":
        return _text_header(h["text"], contact)
    media = {"link": h["url"].strip()} if h["source"] == "url" else {MEDIA_REF: h["media_id"]}
    return {"type": h["type"], h["type"]: media}


def _buttons(p: dict, contact: ContactInfo, _token: str) -> dict:
    buttons = [{"type": "reply", "reply": {"id": b["id"].strip(), "title": b["title"].strip()}} for b in p["buttons"]]
    return _frame("button", p, contact, {"buttons": buttons}, header=_header(p["header"], contact))


def _list(p: dict, contact: ContactInfo, _token: str) -> dict:
    # Rows sharing a section name are grouped under it, in the order the sections first appear.
    sections: dict[str, list] = {}
    for r in p["rows"]:
        row = {"id": r["id"].strip(), "title": r["title"].strip()}
        if r["description"].strip():
            row["description"] = r["description"].strip()
        sections.setdefault(r["section"].strip(), []).append(row)
    # A section title is required; a single unnamed section takes the menu button's text.
    action = {"button": p["button"].strip(),
              "sections": [{"title": title or p["button"].strip(), "rows": rows} for title, rows in sections.items()]}
    return _frame("list", p, contact, action, header=_text_header(p["header_text"], contact))


def _cta_url(p: dict, contact: ContactInfo, _token: str) -> dict:
    action = {"name": "cta_url", "parameters": {"display_text": p["label"].strip(), "url": render(p["url"], contact, url=True)}}
    return _frame("cta_url", p, contact, action, header=_header(p["header"], contact))


def _location_request(p: dict, contact: ContactInfo, _token: str) -> dict:
    return _frame("location_request_message", p, contact, {"name": "send_location"})


def _flow(p: dict, contact: ContactInfo, token: str) -> dict:
    params: dict = {"flow_message_version": "3", "flow_token": token or "unused", "flow_id": p["flow_id"],
                    "flow_cta": p["cta"].strip(), "mode": p["mode"], "flow_action": "navigate"}
    if p["screen"].strip():
        payload: dict = {"screen": p["screen"].strip()}
        data = {f["field"].strip(): render(f["value"], contact) for f in p["prefill"] if f["field"].strip()}
        if data:
            payload["data"] = data
        params["flow_action_payload"] = payload
    return _frame("flow", p, contact, {"name": "flow", "parameters": params}, header=_text_header(p["header_text"], contact))


def _media_carousel(p: dict, contact: ContactInfo, _token: str) -> dict:
    cards = []
    for i, c in enumerate(p["cards"]):
        if p["button_type"] == "url":
            action = {"name": "cta_url", "parameters": {"display_text": c["button_label"].strip(), "url": render(c["url"], contact, url=True)}}
        else:
            action = {"buttons": [{"type": "quick_reply", "quick_reply": {"id": c["reply_id"].strip(), "title": c["button_label"].strip()}}]}
        # Meta's examples type every media card "cta_url", quick replies included.
        card: dict = {"card_index": i, "type": "cta_url", "header": {"type": c["media_type"], c["media_type"]: {"link": c["media_url"].strip()}}}
        if c["text"].strip():
            card["body"] = {"text": render(c["text"], contact)}
        card["action"] = action
        cards.append(card)
    return {"type": "carousel", "body": {"text": render(p["body"], contact)}, "action": {"cards": cards}}


def _product(p: dict, contact: ContactInfo, _token: str) -> dict:
    action = {"catalog_id": p["catalog_id"], "product_retailer_id": p["product"]["retailer_id"]}
    return _frame("product", p, contact, action)


def _product_list(p: dict, contact: ContactInfo, _token: str) -> dict:
    sections = [{"title": s["title"].strip(), "product_items": [{"product_retailer_id": x["retailer_id"]} for x in s["products"]]}
                for s in p["sections"]]
    return _frame("product_list", p, contact, {"catalog_id": p["catalog_id"], "sections": sections},
                  header=_text_header(p["header_text"], contact))


def _catalog(p: dict, contact: ContactInfo, _token: str) -> dict:
    action: dict = {"name": "catalog_message"}
    if p["thumbnail"]:
        action["parameters"] = {"thumbnail_product_retailer_id": p["thumbnail"]["retailer_id"]}
    return _frame("catalog_message", p, contact, action)


def _product_carousel(p: dict, contact: ContactInfo, _token: str) -> dict:
    cards = [{"card_index": i, "type": "product", "action": {"product_retailer_id": x["retailer_id"], "catalog_id": p["catalog_id"]}}
             for i, x in enumerate(p["products"])]
    return {"type": "carousel", "body": {"text": render(p["body"], contact)}, "action": {"cards": cards}}


def _address_request(p: dict, contact: ContactInfo, _token: str) -> dict:
    params: dict = {"country": "IN"}
    values = {}
    if p["prefill_name"] and contact.value("contact.name"):
        values["name"] = contact.value("contact.name")
    if p["prefill_phone"] and contact.phone:
        values["phone_number"] = contact.phone
    if values:
        params["values"] = values
    return _frame("address_message", p, contact, {"name": "address_message", "parameters": params},
                  header=_text_header(p["header_text"], contact))


INTERACTIVE = {
    "send_buttons": _buttons, "send_list": _list, "send_cta_url": _cta_url,
    "send_location_request": _location_request, "send_flow": _flow, "send_media_carousel": _media_carousel,
    "send_product": _product, "send_product_list": _product_list, "send_catalog": _catalog,
    "send_product_carousel": _product_carousel, "send_address_request": _address_request,
}


# ---- Template messages: the template's own wording, with the step's values filled in ----

def _params(values: list[dict], contact: ContactInfo) -> list[dict]:
    # Named templates ({{first_name}}) say which value is which; numbered ones go in order.
    return [{"type": "text", "text": render(v["value"], contact), **({} if v["token"].isdigit() else {"parameter_name": v["token"]})}
            for v in values]


def _product_ref(product: dict, catalog_id: str) -> dict:
    return {"product_retailer_id": product["retailer_id"], "catalog_id": catalog_id}


def quick_reply_payload(token: str, port: str) -> str:
    """What a template's quick reply sends back when tapped: the port, tagged with the step that sent
    it (token), so a tap on an older message from another step or flow isn't taken as this one's."""
    return f"{payload_tag(token)}:{port}"


def payload_tag(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _template_buttons(buttons: list[dict], contact: ContactInfo, token: str) -> list[dict]:
    out = []
    for b in buttons:
        if b["type"] == "quick_reply":
            # Comes back as the tap's payload, which picks the step's port (classify_reply).
            param = {"type": "payload", "payload": quick_reply_payload(token, f"qr{b['index']}")}
        elif b["type"] == "url":
            param = {"type": "text", "text": render(b["value"], contact, url=True)}
        else:
            param = {"type": "coupon_code", "coupon_code": render(b["value"], contact)}
        out.append({"type": "button", "sub_type": b["type"], "index": str(b["index"]), "parameters": [param]})
    return out


def _template_header(p: dict, contact: ContactInfo) -> dict | None:
    if p["header"]:
        return {"type": "header", "parameters": _params(p["header"], contact)}
    if m := p["header_media"]:
        media: dict = {"link": render(m["url"], contact)} if m["source"] == "url" else {MEDIA_REF: m["media_id"]}
        if m["format"] == "document" and m["filename"].strip():
            media["filename"] = m["filename"].strip()
        return {"type": "header", "parameters": [{"type": m["format"], m["format"]: media}]}
    if loc := p["header_location"]:
        location = {k: loc[k].strip() for k in ("latitude", "longitude", "name", "address") if loc[k].strip()}
        return {"type": "header", "parameters": [{"type": "location", "location": location}]}
    if p["template_type"] == "SPM" and p["product"]:
        return {"type": "header", "parameters": [{"type": "product", "product": _product_ref(p["product"], p["catalog_id"])}]}
    return None


def _card(card: dict, i: int, catalog_id: str, contact: ContactInfo, token: str) -> dict:
    if card["format"] == "product":
        header = {"type": "product", "product": _product_ref(card["product"], catalog_id)}
    else:
        header = {"type": card["format"], card["format"]: {"link": render(card["media_url"], contact)}}
    components = [{"type": "header", "parameters": [header]}]
    if card["body"]:
        components.append({"type": "body", "parameters": _params(card["body"], contact)})
    return {"card_index": i, "components": components + _template_buttons(card["buttons"], contact, token)}


def _offer_ends(p: dict) -> int:
    """When a limited-time offer ends, in Unix milliseconds."""
    if p["offer_ends"] == "date":
        return int(datetime.fromisoformat(p["offer_ends_at"]).timestamp() * 1000)
    return int((time.time() + OFFER_ENDS[p["offer_ends"]]) * 1000)


def template_message(p: dict, contact: ContactInfo, token: str = "") -> dict:
    """The template object for the messages endpoint: name, language and the send-time components
    for the template's type. A step saved with a code (one-time passwords) sends it as the body and
    as the copy or autofill button, which is how Meta wants authentication templates sent."""
    components: list[dict] = []
    if p["template_type"] == "AUTHENTICATION":
        code = render(p.get("code", ""), contact)
        components = [{"type": "body", "parameters": [{"type": "text", "text": code}]},
                      {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": code}]}]
        return {"name": p["template_name"], "language": {"code": p["language_code"]}, "components": components}
    if header := _template_header(p, contact):
        components.append(header)
    if p["body"]:
        components.append({"type": "body", "parameters": _params(p["body"], contact)})
    if p["offer_ends"]:
        components.append({"type": "limited_time_offer", "parameters": [
            {"type": "limited_time_offer", "limited_time_offer": {"expiration_time_ms": _offer_ends(p)}}]})
    components += _template_buttons(p["buttons"], contact, token)
    if p["template_type"] in ("CATALOG", "MPM"):
        action: dict = {}
        thumbnail = p["thumbnail"] or next((x for s in p["sections"] for x in s["products"]), None)
        if thumbnail:
            action["thumbnail_product_retailer_id"] = thumbnail["retailer_id"]
        if p["template_type"] == "MPM":
            action["sections"] = [{"title": s["title"].strip(), "product_items": [{"product_retailer_id": x["retailer_id"]} for x in s["products"]]}
                                  for s in p["sections"]]
        if action:
            # Meta's examples spell these "CATALOG" and "mpm".
            components.append({"type": "button", "sub_type": "CATALOG" if p["template_type"] == "CATALOG" else "mpm", "index": "0",
                               "parameters": [{"type": "action", "action": action}]})
    if p["cards"]:
        components.append({"type": "carousel", "cards": [_card(c, i, p["catalog_id"], contact, token) for i, c in enumerate(p["cards"])]})
    return {"name": p["template_name"], "language": {"code": p["language_code"]}, "components": components}


# ---- Replies to waiting steps ----

def reply_of(message: dict) -> dict:
    """The parts of an inbound webhook message a waiting step looks at, and what it can save:
    text is what they wrote, tapped or captioned; fields are a form's or a pin's details."""
    kind = message.get("type")
    interactive = message.get("interactive") or {}
    out = {"id": message.get("id"), "type": kind, "timestamp": message.get("timestamp"),
           "reply_type": interactive.get("type") if kind == "interactive" else None, "reply_id": None, "flow_token": None,
           "text": "", "fields": {}}
    if kind == "text":
        out["text"] = (message.get("text") or {}).get("body") or ""
    elif kind == "button":  # a template's quick reply
        button = message.get("button") or {}
        out["text"], out["fields"] = button.get("text") or "", {"id": button.get("payload") or ""}
    elif kind == "location":
        loc = message.get("location") or {}
        out["fields"] = {k: str(loc[k]) for k in ("latitude", "longitude", "name", "address") if loc.get(k) not in (None, "")}
        named = ", ".join(str(loc[k]).strip() for k in ("name", "address") if str(loc.get(k) or "").strip())
        out["text"] = named or ", ".join(out["fields"][k] for k in ("latitude", "longitude") if k in out["fields"])
    elif kind in ("image", "video", "document"):
        out["text"] = (message.get(kind) or {}).get("caption") or ""
    elif kind == "interactive":
        for key in ("button_reply", "list_reply"):
            if key in interactive:
                reply = interactive[key] or {}
                out["reply_id"], out["text"] = reply.get("id"), reply.get("title") or ""
                out["fields"] = {"id": reply.get("id") or "", **({"description": reply["description"]} if reply.get("description") else {})}
        if "call_permission_reply" in interactive:  # the answer to a call permission request
            response = (interactive["call_permission_reply"] or {}).get("response")
            out["reply_id"], out["text"] = response, {"accept": "Allowed", "reject": "Declined"}.get(response, "")
        if "nfm_reply" in interactive:
            nfm = interactive["nfm_reply"] or {}
            out["reply_id"] = nfm.get("name")  # "flow" or "address_message"
            try:
                response = json.loads(nfm.get("response_json") or "{}") or {}
            except ValueError:
                response = {}
            if isinstance(response, dict):
                out["flow_token"] = response.get("flow_token")
                if out["reply_id"] == "address_message":
                    values = response.get("values") if isinstance(response.get("values"), dict) else {}
                    out["fields"] = _fields(values)
                    out["text"] = ", ".join(out["fields"][k] for k in ADDRESS_LINE if out["fields"].get(k, "").strip())
                else:
                    out["fields"] = _fields({k: v for k, v in response.items() if k != "flow_token"})
                    out["text"] = ", ".join(f"{k}: {v}" for k, v in out["fields"].items())
    return out


# An address reply's parts, in the order they read as one line.
ADDRESS_LINE = ("house_number", "floor_number", "tower_number", "building_name", "address", "landmark_area",
                "city", "state", "in_pin_code")


def _fields(values: dict) -> dict[str, str]:
    """A form's answers as text, under names a {{variable}} can use (lower-case, digits and _)."""
    out = {}
    for key, value in values.items():
        name = re.sub(r"[^a-z0-9_]+", "_", str(key).lower()).strip("_")
        if not name or value is None:
            continue
        if isinstance(value, bool):
            value = "yes" if value else "no"
        elif isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        elif isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=False)
        out[name] = str(value)
    return out


def saved_answer(reply: dict) -> dict[str, str]:
    """What a step's save_as keeps from a reply: "" for the answer itself, then its parts."""
    return {"": reply.get("text") or "", **(reply.get("fields") or {})}


def classify_reply(node_type: str, props: dict, reply: dict, *, flow_token: str = "") -> str:
    """The port a waiting step follows for the contact's reply; "other" if it isn't an answer."""
    props = NODE_CATALOG[node_type].properties.model_validate(props).model_dump()
    rtype, rid = reply.get("reply_type"), reply.get("reply_id")
    if node_type == "send_question":
        return "answered"
    if node_type == "send_buttons" and rtype == "button_reply":
        return next((b["key"] for b in props["buttons"] if b["id"].strip() == rid), "other")
    if node_type == "send_list" and rtype == "list_reply":
        return next((r["key"] for r in props["rows"] if r["id"].strip() == rid), "other")
    if node_type == "send_location_request" and reply.get("type") == "location":
        return "shared"
    if node_type == "send_flow" and rtype == "nfm_reply" and rid == "flow":
        # A submission from another Flow message (another run's token) isn't this step's answer.
        token = reply.get("flow_token")
        return "submitted" if not token or token in ("unused", flow_token) else "other"
    if node_type == "send_address_request" and rtype == "nfm_reply" and rid == "address_message":
        return "submitted"
    if node_type == "send_template_call_permission" and rtype == "call_permission_reply":
        return {"accept": "allowed", "reject": "declined"}.get(rid, "other")
    if NODE_CATALOG[node_type].group == "templates" and reply.get("type") == "button":
        # flow_token is the step's token here (FlowWorkflow._token).
        payload = (reply.get("fields") or {}).get("id")
        ports = NODE_CATALOG[node_type].properties.model_validate(props).reply_ports()
        return next((port for port in ports if payload == quick_reply_payload(flow_token, port)), "other")
    return "other"

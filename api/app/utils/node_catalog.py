"""Every node type a flow can use. Lives in code, not the DB: a node in a
saved flow stores only its type and property values, and this catalog says
which properties that type takes and which output ports it has.

Properties default to empty so a draft can be saved half-built; `problems()`
says what still has to be filled in before the flow can go live."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.models.ids import Id

NodeKind = Literal["trigger", "action"]
NodeGroup = Literal["triggers", "messages", "interactive", "templates"]
MatchMode = Literal["exact", "contains", "starts", "regex"]
Source = Literal["text", "button_reply", "list_reply", "media_caption"]
WindowFallback = Literal["template", "skip", "error"]
MediaKind = Literal["image", "video", "audio", "document", "sticker"]

# Text and captions may use {{contact.first_name}} or {{contact.first_name|there}}, where the part
# after the | is sent when the contact has no value. Names are lower-case, so {{1}} stays literal.
VARIABLE = re.compile(r"\{\{\s*([a-z_][a-z0-9_.]*)\s*(?:\|([^{}]*))?\}\}")
# trigger.text is the message that started the run.
VARIABLES = ("contact.first_name", "contact.name", "contact.phone", "trigger.text")
# An answer a waiting step saved: {{vars.size}}, or one of its parts, e.g. {{vars.size.id}}.
SAVED_VARIABLE = re.compile(r"vars\.([a-z][a-z0-9_]*)(?:\.[a-z0-9_]+)?")
SAVE_AS = re.compile(r"[a-z][a-z0-9_]*")
TEXT_MAX = 4096
CAPTION_MAX = 1024


PauseUnit = Literal["minutes", "hours", "days"]
PAUSE_UNITS: dict[str, int] = {"minutes": 60, "hours": 60 * 60, "days": 24 * 60 * 60}
# The longest pause a step can take before the next one, in seconds.
PAUSE_MAX = 30 * 24 * 60 * 60


class Pause(BaseModel):
    amount: int = Field(default=1, ge=0, le=PAUSE_MAX // 60)
    unit: PauseUnit = "hours"

    def seconds(self) -> int:
        return self.amount * PAUSE_UNITS[self.unit]


class NextStep(BaseModel):
    """When the run goes on to the next step: right away, after a pause, or (steps that wait,
    see WaitingProperties) when the contact replies. Only one of them: a step that waits for a
    reply has no pause."""

    pause: Pause | None = None

    @model_validator(mode="after")
    def _one_way_on(self):
        ports = getattr(self, "ports", None)
        if self.pause is not None and ports is not None and "out" not in ports():
            self.pause = None
        return self

    def pause_problems(self) -> list[str]:
        if self.pause is None or 60 <= self.pause.seconds() <= PAUSE_MAX:
            return []
        return ["a pause is between 1 minute and 30 days"]


class KeywordTriggerProperties(NextStep):
    keywords: list[str] = []
    match_mode: MatchMode = "contains"
    whole_words: bool = True
    ignore_case_accents: bool = True
    ignore_spaces_emoji: bool = True
    look_in: list[Source] = ["text", "button_reply", "list_reply", "media_caption"]

    def problems(self) -> list[str]:
        out = []
        if not any(k.strip() for k in self.keywords):
            out.append("add at least one keyword")
        if not self.look_in:
            out.append("pick at least one place to look for keywords")
        return out + self.pause_problems()


def _unknown_variables(text: str) -> list[str]:
    # Whether a step saves vars.* is a question for the whole graph (schemas.FlowGraph.problems).
    return [f"{{{{{name}}}}} isn't a variable you can use" for name in
            dict.fromkeys(m.group(1) for m in VARIABLE.finditer(text))
            if name not in VARIABLES and not SAVED_VARIABLE.fullmatch(name)]


def saved_names_used(value) -> set[str]:
    """The saved answers ({{vars.<name>}}) a step's settings refer to, anywhere in them."""
    if isinstance(value, str):
        return {m.group(1) for v in VARIABLE.finditer(value) if (m := SAVED_VARIABLE.fullmatch(v.group(1)))}
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return set()
    return set().union(*(saved_names_used(v) for v in value))


class SessionMessageProperties(NextStep):
    """Settings every free-form (session) message shares. WhatsApp only delivers these within 24
    hours of the contact's last message; outside it only templates can be sent."""

    # Quote the message that started the flow.
    reply_to_trigger: bool = False
    if_window_closed: WindowFallback = "error"
    # Defined further down; pydantic resolves the name on first use.
    fallback_template: "SendTemplateMessageProperties" = Field(default_factory=lambda: SendTemplateMessageProperties())

    def problems(self) -> list[str]:
        out = self.content_problems() + self.pause_problems()
        if self.if_window_closed == "template":
            out += [f"fallback template: {p}" for p in self.fallback_template.problems()]
        return out

    def content_problems(self) -> list[str]:
        return []


class SendTextProperties(SessionMessageProperties):
    text: str = Field(default="", max_length=TEXT_MAX)
    preview_url: bool = False

    def content_problems(self) -> list[str]:
        return _unknown_variables(self.text) if self.text.strip() else ["write the message"]


class MediaProperties(SessionMessageProperties):
    """A file from the flow media library (uploaded once, reused) or a public HTTPS link WhatsApp
    downloads itself. Meta recommends uploading: links are slower and fail if the host is down."""

    source: Literal["file", "url"] = "file"
    media_id: Id | None = None
    url: str = Field(default="", max_length=2048)

    def content_problems(self) -> list[str]:
        if self.source == "file":
            return [] if self.media_id else ["choose a file"]
        if not self.url.strip():
            return ["add the file's link"]
        return [] if re.fullmatch(r"https://[^\s/]+\.[^\s/]+(/\S*)?", self.url.strip()) else ["the link must be a public https:// address"]


class CaptionedMediaProperties(MediaProperties):
    caption: str = Field(default="", max_length=CAPTION_MAX)

    def content_problems(self) -> list[str]:
        return super().content_problems() + _unknown_variables(self.caption)


class SendImageProperties(CaptionedMediaProperties):
    pass


class SendVideoProperties(CaptionedMediaProperties):
    pass


class SendDocumentProperties(CaptionedMediaProperties):
    # What the customer sees; WhatsApp picks the file icon from its extension.
    filename: str = Field(default="", max_length=240)


class SendAudioProperties(MediaProperties):
    # A voice message: needs an OGG file with the Opus codec.
    voice: bool = False


class SendStickerProperties(MediaProperties):
    pass


def _coordinate(value: str, limit: float) -> bool:
    try:
        return re.fullmatch(r"-?\d{1,3}(\.\d+)?", value.strip()) is not None and abs(float(value)) <= limit
    except ValueError:
        return False


class SendLocationProperties(SessionMessageProperties):
    # Decimal degrees, kept as typed: the Cloud API takes them as strings.
    latitude: str = Field(default="", max_length=32)
    longitude: str = Field(default="", max_length=32)
    name: str = Field(default="", max_length=1000)
    address: str = Field(default="", max_length=1000)

    def content_problems(self) -> list[str]:
        if not (self.latitude.strip() and self.longitude.strip()):
            return ["add the latitude and longitude"]
        out = []
        if not _coordinate(self.latitude, 90):
            out.append("latitude must be a number between -90 and 90")
        if not _coordinate(self.longitude, 180):
            out.append("longitude must be a number between -180 and 180")
        return out


class ContactPhone(BaseModel):
    phone: str = Field(default="", max_length=32)
    type: str = Field(default="CELL", max_length=20)
    # Sends wa_id, so the card shows Message and Save contact; without it WhatsApp shows Invite.
    on_whatsapp: bool = True


class ContactEmail(BaseModel):
    email: str = Field(default="", max_length=320)
    type: str = Field(default="WORK", max_length=20)


class ContactAddress(BaseModel):
    street: str = Field(default="", max_length=200)
    city: str = Field(default="", max_length=100)
    state: str = Field(default="", max_length=100)
    zip: str = Field(default="", max_length=20)
    country: str = Field(default="", max_length=100)
    type: str = Field(default="WORK", max_length=20)


class ContactCard(BaseModel):
    name: str = Field(default="", max_length=200)
    phones: list[ContactPhone] = Field(default_factory=lambda: [ContactPhone()], max_length=10)
    emails: list[ContactEmail] = Field(default=[], max_length=10)
    company: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=200)
    website: str = Field(default="", max_length=500)
    addresses: list[ContactAddress] = Field(default=[], max_length=5)
    birthday: str = Field(default="", max_length=10)  # YYYY-MM-DD

    def problems(self) -> list[str]:
        out = [] if self.name.strip() else ["add a display name"]
        for p in self.phones:
            digits = re.sub(r"\D", "", p.phone)
            if p.phone.strip() and not 7 <= len(digits) <= 15:
                out.append(f"“{p.phone}” isn't a full phone number with country code")
        if any(e.email.strip() and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e.email.strip()) for e in self.emails):
            out.append("check the email address")
        if self.birthday:
            try:
                date.fromisoformat(self.birthday)
            except ValueError:
                out.append("birthday must be a real date")
        return out


class SendContactsProperties(SessionMessageProperties):
    # Meta allows up to 257 per message; a handful reads better.
    contacts: list[ContactCard] = Field(default_factory=lambda: [ContactCard()], max_length=257)

    def content_problems(self) -> list[str]:
        if not self.contacts:
            return ["add a contact"]
        many = len(self.contacts) > 1
        return [f"contact {i}: {p}" if many else p for i, c in enumerate(self.contacts, 1) for p in c.problems()]


# ---- Interactive messages. Limits are the Cloud API's for each type. ----

HEADER_TEXT_MAX = 60
FOOTER_MAX = 60
# How long a step waits for the contact's reply. 23 hours at most: a reply after that comes too
# late for anything but a template, since the 24-hour window started with their last message.
WAIT_TIMEOUTS = {"30m": 30 * 60, "1h": 60 * 60, "4h": 4 * 60 * 60, "23h": 23 * 60 * 60}
WaitTimeout = Literal["30m", "1h", "4h", "23h"]
SAVE_AS_MAX = 32
HTTPS = re.compile(r"https://[^\s/]+\.[^\s/]+(/\S*)?")


def _https_problem(url: str, what: str) -> list[str]:
    # Variables may stand in for parts of a link; check its shape with them filled.
    filled = VARIABLE.sub("x", url.strip())
    if not url.strip():
        return [f"add the {what}"]
    return [] if HTTPS.fullmatch(filled) else [f"the {what} must be a public https:// address"]


def _duplicates(values: list[str], what: str) -> list[str]:
    seen, dupes = set(), set()
    for v in (v.strip().casefold() for v in values if v.strip()):
        (dupes if v in seen else seen).add(v)
    return [f"each {what} must be different"] if dupes else []


class InteractiveHeader(BaseModel):
    type: Literal["none", "text", "image", "video", "document"] = "none"
    text: str = Field(default="", max_length=HEADER_TEXT_MAX)
    # Media headers: a library file or a public link, as for media steps.
    source: Literal["file", "url"] = "file"
    media_id: Id | None = None
    url: str = Field(default="", max_length=2048)

    def problems(self, *, link_only: bool = False) -> list[str]:
        if self.type == "none":
            return []
        if self.type == "text":
            return _unknown_variables(self.text) if self.text.strip() else ["write the header text"]
        if link_only or self.source == "url":
            return [f"header: {p}" for p in _https_problem(self.url, f"{self.type} link")]
        return [] if self.media_id else [f"choose the header {self.type}"]


class WaitingProperties(SessionMessageProperties):
    """A step the contact answers. While waiting it leaves by the answer's own port, by "other"
    for anything else they send, or by "timeout" when they don't reply in time."""

    wait_for_reply: bool = True
    reply_timeout: WaitTimeout = "30m"
    # Keeps the reply for later steps as {{vars.<save_as>}}, for the rest of the run.
    save_as: str = Field(default="", max_length=SAVE_AS_MAX)

    def reply_ports(self) -> list[str]:
        return []

    def ports(self) -> tuple[str, ...]:
        return (*self.reply_ports(), "other", "timeout", "error") if self.wait_for_reply else ("out", "error")

    def problems(self) -> list[str]:
        out = super().problems()
        if self.wait_for_reply and self.save_as and not SAVE_AS.fullmatch(self.save_as):
            out.append("an answer's name starts with a lower-case letter and has only lower-case letters, digits and _")
        return out


class SendQuestionProperties(WaitingProperties):
    """A text message whose answer is whatever the contact sends next. It always waits."""

    text: str = Field(default="", max_length=TEXT_MAX)

    @model_validator(mode="after")
    def _always_waits(self) -> "SendQuestionProperties":
        self.wait_for_reply = True
        return self

    def ports(self) -> tuple[str, ...]:
        return ("answered", "timeout", "error")

    def content_problems(self) -> list[str]:
        return _unknown_variables(self.text) if self.text.strip() else ["write the question"]


class ReplyButton(BaseModel):
    # Stable identity for the button's port: titles and IDs can be edited without losing edges.
    key: str = Field(min_length=1, max_length=40)
    title: str = Field(default="", max_length=20)
    id: str = Field(default="", max_length=256)


class SendButtonsProperties(WaitingProperties):
    header: InteractiveHeader = Field(default_factory=InteractiveHeader)
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    buttons: list[ReplyButton] = Field(
        default_factory=lambda: [ReplyButton(key="b1", title="Yes", id="yes"), ReplyButton(key="b2", title="No", id="no")],
        max_length=3,
    )

    def reply_ports(self) -> list[str]:
        return [b.key for b in self.buttons]

    def content_problems(self) -> list[str]:
        out = self.header.problems() + (_unknown_variables(self.body) if self.body.strip() else ["write the message"])
        out += _unknown_variables(self.footer)
        if not self.buttons:
            out.append("add at least one button")
        if any(not b.title.strip() for b in self.buttons):
            out.append("give every button a title")
        if any(not b.id.strip() for b in self.buttons):
            out.append("give every button a reply ID")
        out += _duplicates([b.title for b in self.buttons], "button title")
        out += _duplicates([b.id for b in self.buttons], "reply ID")
        out += _duplicates([b.key for b in self.buttons], "button key")
        return out


class ListRow(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    section: str = Field(default="", max_length=24)
    title: str = Field(default="", max_length=24)
    description: str = Field(default="", max_length=72)
    id: str = Field(default="", max_length=200)


class SendListProperties(WaitingProperties):
    # List messages only take a text header.
    header_text: str = Field(default="", max_length=HEADER_TEXT_MAX)
    body: str = Field(default="", max_length=4096)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    button: str = Field(default="", max_length=20)
    rows: list[ListRow] = Field(default_factory=lambda: [ListRow(key="r1")], max_length=10)

    def reply_ports(self) -> list[str]:
        return [r.key for r in self.rows]

    def content_problems(self) -> list[str]:
        out = _unknown_variables(self.header_text) + (_unknown_variables(self.body) if self.body.strip() else ["write the message"])
        out += _unknown_variables(self.footer)
        if not self.button.strip():
            out.append("name the menu button")
        if not self.rows:
            out.append("add at least one row")
        if any(not r.title.strip() for r in self.rows):
            out.append("give every row a title")
        if any(not r.id.strip() for r in self.rows):
            out.append("give every row a row ID")
        if len({r.section.strip() for r in self.rows}) > 1 and any(not r.section.strip() for r in self.rows):
            out.append("with more than one section, every row needs a section name")
        out += _duplicates([r.id for r in self.rows], "row ID")
        out += _duplicates([r.key for r in self.rows], "row key")
        return out


class SendCtaUrlProperties(SessionMessageProperties):
    # Meta documents CTA URL media headers as public links only.
    header: InteractiveHeader = Field(default_factory=lambda: InteractiveHeader(source="url"))
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    label: str = Field(default="", max_length=20)
    url: str = Field(default="", max_length=2000)

    def content_problems(self) -> list[str]:
        out = self.header.problems(link_only=True) + (_unknown_variables(self.body) if self.body.strip() else ["write the message"])
        out += _unknown_variables(self.footer) + _unknown_variables(self.url)
        if not self.label.strip():
            out.append("name the button")
        return out + _https_problem(self.url, "link")


class SendLocationRequestProperties(WaitingProperties):
    body: str = Field(default="", max_length=1024)

    def reply_ports(self) -> list[str]:
        return ["shared"]

    def content_problems(self) -> list[str]:
        return _unknown_variables(self.body) if self.body.strip() else ["write the message"]


class FlowPrefill(BaseModel):
    # A field the Flow's first screen declares in its data, and the value to fill it with.
    field: str = Field(default="", max_length=80)
    value: str = Field(default="", max_length=500)


class SendFlowProperties(WaitingProperties):
    flow_id: str = Field(default="", max_length=40)
    flow_name: str = Field(default="", max_length=200)  # shown on the card; the ID is what's sent
    mode: Literal["published", "draft"] = "published"
    # The entry screen to open on; empty opens the Flow's first entry screen.
    screen: str = Field(default="", max_length=80)
    cta: str = Field(default="", max_length=30)
    prefill: list[FlowPrefill] = Field(default=[], max_length=20)
    header_text: str = Field(default="", max_length=HEADER_TEXT_MAX)
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    # The fields the Flow sends back, as later steps' messages pick them ({{vars.<save_as>.<field>}}).
    # OpenPing can't read them from the Flow, so the builder lists them; every field is saved anyway.
    reply_fields: list[str] = Field(default=[], max_length=30)

    def reply_ports(self) -> list[str]:
        return ["submitted"]

    def content_problems(self) -> list[str]:
        out = [] if self.flow_id else ["choose a WhatsApp Flow"]
        if not self.cta.strip():
            out.append("name the button")
        out += _unknown_variables(self.header_text) + (_unknown_variables(self.body) if self.body.strip() else ["write the message"])
        out += _unknown_variables(self.footer)
        filled = [p for p in self.prefill if p.field.strip() or p.value.strip()]
        if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p.field.strip()) for p in filled):
            out.append("prefill field names must be the Flow's data field names (letters, digits, _)")
        if filled and not self.screen.strip():
            out.append("name the screen to prefill")
        for p in filled:
            out += _unknown_variables(p.value)
        if any(not re.fullmatch(r"[a-z0-9_]+", f) for f in self.reply_fields):
            out.append("reply field names are the Flow's, in lower case (letters, digits, _)")
        return out


class CarouselCard(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    media_type: Literal["image", "video"] = "image"
    media_url: str = Field(default="", max_length=2048)
    text: str = Field(default="", max_length=160)
    button_label: str = Field(default="", max_length=20)
    url: str = Field(default="", max_length=2000)
    reply_id: str = Field(default="", max_length=256)


class SendMediaCarouselProperties(SessionMessageProperties):
    body: str = Field(default="", max_length=1024)
    # Every card must use the same kind and number of buttons; one each here.
    button_type: Literal["url", "reply"] = "url"
    cards: list[CarouselCard] = Field(default_factory=lambda: [CarouselCard(key="c1"), CarouselCard(key="c2")], max_length=10)

    def content_problems(self) -> list[str]:
        out = _unknown_variables(self.body) if self.body.strip() else ["write the message"]
        if len(self.cards) < 2:
            out.append("add at least two cards")
        for i, c in enumerate(self.cards, 1):
            out += [f"card {i}: {p}" for p in _https_problem(c.media_url, f"{c.media_type} link")]
            if c.text.count("\n") > 2:
                out.append(f"card {i}: card text can have at most 2 line breaks")
            if not c.button_label.strip():
                out.append(f"card {i}: name the button")
            if self.button_type == "url":
                out += [f"card {i}: {p}" for p in _https_problem(c.url, "button link")]
            elif not c.reply_id.strip():
                out.append(f"card {i}: give the button a reply ID")
        if self.button_type == "reply":
            out += _duplicates([c.reply_id for c in self.cards], "reply ID")
        return out


class CatalogProduct(BaseModel):
    retailer_id: str = Field(min_length=1, max_length=200)  # the product's SKU (Content ID)
    name: str = Field(default="", max_length=300)  # shown in the builder only


class CatalogProperties(SessionMessageProperties):
    # The catalog connected to this WhatsApp account, picked in the builder.
    catalog_id: str = Field(default="", max_length=40)

    def catalog_problems(self) -> list[str]:
        return [] if self.catalog_id else ["choose a catalog"]


class SendProductProperties(CatalogProperties):
    product: CatalogProduct | None = None
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)

    def content_problems(self) -> list[str]:
        out = self.catalog_problems() + ([] if self.product else ["choose a product"])
        return out + _unknown_variables(self.body) + _unknown_variables(self.footer)


class ProductSection(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    title: str = Field(default="", max_length=24)
    products: list[CatalogProduct] = Field(default=[], max_length=30)


class SendProductListProperties(CatalogProperties):
    header_text: str = Field(default="", max_length=HEADER_TEXT_MAX)
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    sections: list[ProductSection] = Field(default_factory=lambda: [ProductSection(key="s1")], max_length=10)

    def content_problems(self) -> list[str]:
        out = self.catalog_problems()
        out += _unknown_variables(self.header_text) if self.header_text.strip() else ["write the header"]
        out += _unknown_variables(self.body) if self.body.strip() else ["write the message"]
        out += _unknown_variables(self.footer)
        total = sum(len(s.products) for s in self.sections)
        if not total:
            out.append("add products")
        elif total > 30:
            out.append(f"{total} products: the limit is 30")
        if any(not s.title.strip() for s in self.sections):
            out.append("give every section a title")
        if any(not s.products for s in self.sections):
            out.append("every section needs a product")
        return out


class SendCatalogProperties(SessionMessageProperties):
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    # The message's thumbnail; WhatsApp uses the catalog's first item when it's empty.
    thumbnail: CatalogProduct | None = None

    def content_problems(self) -> list[str]:
        return (_unknown_variables(self.body) if self.body.strip() else ["write the message"]) + _unknown_variables(self.footer)


class SendProductCarouselProperties(CatalogProperties):
    body: str = Field(default="", max_length=1024)
    products: list[CatalogProduct] = Field(default=[], max_length=10)

    def content_problems(self) -> list[str]:
        out = self.catalog_problems() + (_unknown_variables(self.body) if self.body.strip() else ["write the message"])
        if len(self.products) < 2:
            out.append("pick at least two products")
        return out + _duplicates([p.retailer_id for p in self.products], "product")


class SendAddressRequestProperties(WaitingProperties):
    header_text: str = Field(default="", max_length=HEADER_TEXT_MAX)
    body: str = Field(default="", max_length=1024)
    footer: str = Field(default="", max_length=FOOTER_MAX)
    # Prefill from what OpenPing knows about the contact.
    prefill_name: bool = True
    prefill_phone: bool = True

    def reply_ports(self) -> list[str]:
        return ["submitted"]

    def content_problems(self) -> list[str]:
        out = _unknown_variables(self.header_text) + (_unknown_variables(self.body) if self.body.strip() else ["write the message"])
        return out + _unknown_variables(self.footer)


# ---- Template messages. Meta approved the wording; a step fills in only the send-time values. ----

# The template's own type, as stored with it (templates/schemas.py TemplateType).
TemplateType = Literal["STANDARD", "AUTHENTICATION", "CAROUSEL", "LIMITED_TIME_OFFER", "CATALOG", "MPM", "SPM",
                       "CALL_PERMISSION_REQUEST"]
OFFER_ENDS = {"12h": 12 * 60 * 60, "24h": 24 * 60 * 60, "48h": 48 * 60 * 60}
COUPON_MAX = 15


class TemplateValue(BaseModel):
    """What fills one {{token}} of the template's text. It may use the flow's variables."""

    token: str
    # No length limit: steps saved before this kept values of any length, and must still load.
    value: str = ""


class TemplateMedia(BaseModel):
    # The header's file: from the flow media library, or a link (which may hold variables).
    format: Literal["image", "video", "document"] = "image"
    source: Literal["file", "url"] = "file"
    media_id: Id | None = None
    url: str = Field(default="", max_length=2048)
    filename: str = Field(default="", max_length=240)

    def problems(self) -> list[str]:
        if self.source == "file":
            return [] if self.media_id else [f"choose the header {self.format}"]
        return [f"header: {p}" for p in _https_problem(self.url, f"{self.format} link")]


class TemplateLocation(BaseModel):
    latitude: str = Field(default="", max_length=32)
    longitude: str = Field(default="", max_length=32)
    name: str = Field(default="", max_length=1000)
    address: str = Field(default="", max_length=1000)

    def problems(self) -> list[str]:
        if not (self.latitude.strip() and self.longitude.strip()):
            return ["add the header location's latitude and longitude"]
        if not (_coordinate(self.latitude, 90) and _coordinate(self.longitude, 180)):
            return ["the header location needs a latitude from -90 to 90 and a longitude from -180 to 180"]
        return []


class TemplateButton(BaseModel):
    """A template button that takes a value when sent. index is its place among the template's
    buttons, which is how Meta matches the value to it."""

    index: int = Field(ge=0, le=9)
    type: Literal["quick_reply", "url", "copy_code"]
    label: str = Field(default="", max_length=25)
    # The end of a URL button's link, or the code a copy-code button copies. Quick replies: unused.
    value: str = Field(default="", max_length=2000)

    def problems(self) -> list[str]:
        if self.type == "url":
            return [f"add the link ending for “{self.label}”"] if not self.value.strip() else _unknown_variables(self.value)
        if self.type == "copy_code":
            if not self.value.strip():
                return ["add the code"]
            if not VARIABLE.search(self.value) and len(self.value.strip()) > COUPON_MAX:
                return [f"the code can be at most {COUPON_MAX} characters"]
            return _unknown_variables(self.value)
        return []


def _values_problems(values: list[TemplateValue]) -> list[str]:
    out = ["fill in every template variable"] if any(not v.value.strip() for v in values) else []
    return out + [p for v in values for p in _unknown_variables(v.value)]


class TemplateCard(BaseModel):
    # Carousel cards: the template fixes how many there are and what each holds.
    format: Literal["image", "video", "product"] = "image"
    media_url: str = Field(default="", max_length=2048)
    product: CatalogProduct | None = None
    body: list[TemplateValue] = Field(default=[], max_length=20)
    buttons: list[TemplateButton] = Field(default=[], max_length=2)

    def problems(self) -> list[str]:
        if self.format == "product":
            out = [] if self.product else ["choose a product"]
        else:
            out = _https_problem(self.media_url, f"{self.format} link")
        return out + _values_problems(self.body) + [p for b in self.buttons for p in b.problems()]


class SendTemplateMessageProperties(NextStep):
    """An approved template and the values it's sent with. The builder lists the values the template
    takes when it's picked; the template's own type decides how they're sent (messages.py)."""

    template_name: str = ""
    language_code: str = ""
    template_type: TemplateType = "STANDARD"
    # A text header's variable, or the header's file, place or product.
    header: list[TemplateValue] = Field(default=[], max_length=1)
    header_media: TemplateMedia | None = None
    header_location: TemplateLocation | None = None
    body: list[TemplateValue] = Field(default=[], max_length=100)
    buttons: list[TemplateButton] = Field(default=[], max_length=10)
    cards: list[TemplateCard] = Field(default=[], max_length=10)
    # Catalog and product templates.
    catalog_id: str = Field(default="", max_length=40)
    product: CatalogProduct | None = None  # single product
    thumbnail: CatalogProduct | None = None  # catalog and multi-product cover
    sections: list[ProductSection] = Field(default=[], max_length=10)  # multi-product
    # Limited-time offers that expire: a countdown from the send, or a set time (ISO 8601). "" if the
    # template has no expiry.
    offer_ends: Literal["", "12h", "24h", "48h", "date"] = ""
    offer_ends_at: str = Field(default="", max_length=40)
    # A tap on a quick reply (or, for call permission, the answer) leaves by its own port.
    wait_for_reply: bool = False
    reply_timeout: WaitTimeout = "23h"
    save_as: str = Field(default="", max_length=SAVE_AS_MAX)

    @model_validator(mode="before")
    @classmethod
    def _from_components(cls, data):
        # Steps saved before templates took per-part values kept ready-made body parameters.
        if isinstance(data, dict) and "components" in data:
            components = data["components"] or []
            data = {k: v for k, v in data.items() if k != "components"}
            if "body" not in data:
                params = [p for c in components if c.get("type") == "body" for p in c.get("parameters", [])]
                data["body"] = [{"token": p.get("parameter_name") or str(i), "value": p.get("text", "")}
                                for i, p in enumerate(params, 1)]
        return data

    def reply_ports(self) -> list[str]:
        return list(dict.fromkeys(f"qr{b.index}" for b in self.quick_replies()))

    def quick_replies(self) -> list[TemplateButton]:
        cards = self.cards[:1]  # every card has the same buttons
        return [b for b in self.buttons + [b for c in cards for b in c.buttons] if b.type == "quick_reply"]

    def ports(self) -> tuple[str, ...]:
        answers = self.reply_ports()
        if self.wait_for_reply and answers:
            return (*answers, "other", "timeout", "error")
        return ("out", "error")

    def problems(self) -> list[str]:
        if not (self.template_name and self.language_code):
            return ["choose a template"]
        out = _values_problems(self.header) + _values_problems(self.body)
        if self.header_media:
            out += self.header_media.problems()
        if self.header_location:
            out += self.header_location.problems()
        out += [p for b in self.buttons for p in b.problems()]
        many = len(self.cards) > 1
        out += [f"card {i}: {p}" if many else p for i, c in enumerate(self.cards, 1) for p in c.problems()]
        out += self.product_problems() + self.offer_problems() + self.pause_problems()
        if self.wait_for_reply and self.save_as and not SAVE_AS.fullmatch(self.save_as):
            out.append("an answer's name starts with a lower-case letter and has only lower-case letters, digits and _")
        return list(dict.fromkeys(out))

    def product_problems(self) -> list[str]:
        products = self.template_type in ("SPM", "MPM") or any(c.format == "product" for c in self.cards)
        out = ["choose a catalog"] if products and not self.catalog_id else []
        if self.template_type == "SPM" and not self.product:
            out.append("choose a product")
        if self.template_type == "MPM":
            total = sum(len(s.products) for s in self.sections)
            if not total:
                out.append("add products")
            elif total > 30:
                out.append(f"{total} products: the limit is 30")
            if any(not s.title.strip() for s in self.sections):
                out.append("give every section a title")
            if any(not s.products for s in self.sections):
                out.append("every section needs a product")
        return out

    def offer_problems(self) -> list[str]:
        if self.offer_ends != "date":
            return []
        try:
            ends = datetime.fromisoformat(self.offer_ends_at)
        except ValueError:
            return ["choose when the offer ends"]
        return [] if ends.tzinfo else ["choose when the offer ends"]


class SendCallPermissionProperties(SendTemplateMessageProperties):
    template_type: TemplateType = "CALL_PERMISSION_REQUEST"
    wait_for_reply: bool = True

    def reply_ports(self) -> list[str]:
        return ["allowed", "declined"]


class SendOtpProperties(SendTemplateMessageProperties):
    """Meta writes an authentication template's text; the step sends only the code."""

    template_type: TemplateType = "AUTHENTICATION"
    # A fresh code each run, or one from a variable (e.g. made by your own system).
    code_source: Literal["generate", "variable"] = "generate"
    code_length: Literal["4", "6", "8"] = "6"
    code: str = Field(default="", max_length=200)
    # A generated code is kept as {{vars.<save_as>}} so a later step can use it.
    save_as: str = Field(default="otp", max_length=SAVE_AS_MAX)

    def reply_ports(self) -> list[str]:
        return []

    def problems(self) -> list[str]:
        out = super().problems()
        if not (self.template_name and self.language_code):
            return out
        if self.code_source == "variable" and not self.code.strip():
            out.append("add the code")
        elif self.code_source == "variable" and not VARIABLE.search(self.code) and len(self.code.strip()) > COUPON_MAX:
            out.append(f"the code can be at most {COUPON_MAX} characters")
        out += _unknown_variables(self.code) if self.code_source == "variable" else []
        if self.code_source == "generate" and self.save_as and not SAVE_AS.fullmatch(self.save_as):
            out.append("an answer's name starts with a lower-case letter and has only lower-case letters, digits and _")
        return out


@dataclass(frozen=True)
class CatalogNode:
    kind: NodeKind
    label: str
    properties: type[BaseModel]
    group: NodeGroup = "messages"
    outputs: tuple[str, ...] = ("out",)
    # "session" steps only deliver within 24 hours of the contact's last message.
    window: Literal["any", "session"] = "any"
    # What the steps library shows next to the step, e.g. a requirement.
    tag: str = ""

    def ports(self, properties: dict) -> tuple[str, ...]:
        """Output ports for this node's settings; waiting steps have one per expected answer."""
        model = self.properties.model_validate(properties)
        return model.ports() if hasattr(model, "ports") else self.outputs


# Session messages leave by "out" once sent (or skipped), by "error" when WhatsApp refused them or
# the 24-hour window had closed. An unconnected "error" ends the flow there.
_SESSION = {"group": "messages", "outputs": ("out", "error"), "window": "session", "tag": "24h"}
_INTERACTIVE = {**_SESSION, "group": "interactive"}
_TEMPLATE = {"group": "templates", "outputs": ("out", "error")}
# Catalog steps need a Meta catalog connected to the WhatsApp account.
_CATALOG = {**_INTERACTIVE, "tag": "Catalog"}

NODE_CATALOG: dict[str, CatalogNode] = {
    "keyword_trigger": CatalogNode("trigger", "Keyword", KeywordTriggerProperties, group="triggers"),
    "send_text": CatalogNode("action", "Text", SendTextProperties, **_SESSION),
    "send_image": CatalogNode("action", "Image", SendImageProperties, **_SESSION),
    "send_video": CatalogNode("action", "Video", SendVideoProperties, **_SESSION),
    "send_audio": CatalogNode("action", "Audio", SendAudioProperties, **_SESSION),
    "send_document": CatalogNode("action", "Document", SendDocumentProperties, **_SESSION),
    "send_sticker": CatalogNode("action", "Sticker", SendStickerProperties, **_SESSION),
    "send_location": CatalogNode("action", "Location", SendLocationProperties, **_SESSION),
    "send_contacts": CatalogNode("action", "Contact card", SendContactsProperties, **_SESSION),
    "send_question": CatalogNode("action", "Question", SendQuestionProperties, **_INTERACTIVE),
    "send_buttons": CatalogNode("action", "Reply buttons", SendButtonsProperties, **_INTERACTIVE),
    "send_list": CatalogNode("action", "List message", SendListProperties, **_INTERACTIVE),
    "send_cta_url": CatalogNode("action", "CTA URL button", SendCtaUrlProperties, **_INTERACTIVE),
    "send_location_request": CatalogNode("action", "Location request", SendLocationRequestProperties, **_INTERACTIVE),
    "send_flow": CatalogNode("action", "WhatsApp Flow", SendFlowProperties, **_INTERACTIVE),
    "send_media_carousel": CatalogNode("action", "Media carousel", SendMediaCarouselProperties, **_INTERACTIVE),
    "send_product": CatalogNode("action", "Single product", SendProductProperties, **_CATALOG),
    "send_product_list": CatalogNode("action", "Multi-product", SendProductListProperties, **_CATALOG),
    "send_catalog": CatalogNode("action", "Catalog", SendCatalogProperties, **_CATALOG),
    "send_product_carousel": CatalogNode("action", "Product carousel", SendProductCarouselProperties, **_CATALOG),
    # Meta offers address messages only to businesses in India messaging Indian numbers.
    "send_address_request": CatalogNode("action", "Address request", SendAddressRequestProperties, **{**_INTERACTIVE, "tag": "India"}),
    # Templates send any time, even outside the 24-hour window. One step per kind of template.
    "send_template_message": CatalogNode("action", "Standard template", SendTemplateMessageProperties, **_TEMPLATE),
    "send_template_carousel": CatalogNode("action", "Media card carousel", SendTemplateMessageProperties, **_TEMPLATE, tag="Marketing"),
    "send_template_offer": CatalogNode("action", "Limited-time offer", SendTemplateMessageProperties, **_TEMPLATE, tag="Marketing"),
    "send_template_coupon": CatalogNode("action", "Coupon code", SendTemplateMessageProperties, **_TEMPLATE, tag="Marketing"),
    "send_template_products": CatalogNode("action", "Catalog & products", SendTemplateMessageProperties, **_TEMPLATE, tag="Marketing"),
    "send_template_call_permission": CatalogNode("action", "Call permission request", SendCallPermissionProperties, **_TEMPLATE),
    "send_template_otp": CatalogNode("action", "One-time password", SendOtpProperties, **_TEMPLATE, tag="Auth"),
}

MEDIA_NODES: dict[str, MediaKind] = {
    "send_image": "image", "send_video": "video", "send_audio": "audio",
    "send_document": "document", "send_sticker": "sticker",
}

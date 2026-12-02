"""Check send-time payloads against Meta's OpenAPI shapes (business-messaging-api_v23.0.yaml).
Run: python -m tests.broadcasts.test_broadcast_payload."""

import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.utils.message_payload import (
    MissingValue,
    build_components,
    media_missing,
    media_outlives_upload,
    missing_variables,
    render_text,
    required_variables,
    unsupported_reason,
)
from app.models.contacts import phone_digits


def contact(name="Ada Lovelace", country="91", number="9876543210", **extra):
    return SimpleNamespace(
        id=1,
        name=name,
        phone={"country_code": country, "number": number},
        instagram_username=extra.get("instagram_username"),
        facebook_user_id=extra.get("facebook_user_id"),
    )


def standard(**parts):
    stored = {
        "type": "STANDARD",
        "header": None,
        "body": {"text": "", "examples": []},
        "footer": None,
        "buttons": [],
        "authentication": None,
        "carousel": [],
        "limited_time_offer": None,
    }
    stored.update(parts)
    return stored


def check(label, condition):
    if not condition:
        print(f"FAIL  {label}")
        raise SystemExit(1)
    print(f"ok    {label}")


# --- phone normalisation ----------------------------------------------------

check("phone joins country code and number", phone_digits({"country_code": "+91", "number": "98765 43210"}) == "919876543210")
# Preserve country-code-like national prefixes (Italian 39x, Kazakh 7xx); stripping them would
# message another person.
check("phone keeps an italian mobile intact", phone_digits({"country_code": "39", "number": "3912345678"}) == "393912345678")
check("phone keeps a kazakh mobile intact", phone_digits({"country_code": "7", "number": "7012345678"}) == "77012345678")
check("phone of nothing is empty", phone_digits(None) == "")

# --- positional body --------------------------------------------------------

positional = standard(body={"text": "Hi {{1}}, take {{2}} off this week.", "examples": ["Ada", "50%"]})

check("positional format detected", required_variables(positional)["parameter_format"] == "POSITIONAL")
check("body tokens reported", required_variables(positional)["body"]["tokens"] == ["1", "2"])

components = build_components(positional, {"body": {"1": "contact.name", "2": "50%"}}, contact())
check(
    "positional body has no parameter_name",
    components
    == [
        {
            "type": "body",
            "parameters": [
                {"type": "text", "text": "Ada Lovelace"},
                {"type": "text", "text": "50%"},
            ],
        }
    ],
)

# --- named body -------------------------------------------------------------

named = standard(body={"text": "Hi {{first_name}}, your {{item}} is back.", "examples": ["Ada", "kettle"]})

check("named format detected", required_variables(named)["parameter_format"] == "NAMED")
components = build_components(named, {"body": {"first_name": "contact.name", "item": "kettle"}}, contact())
check(
    "named body carries parameter_name",
    components[0]["parameters"]
    == [
        {"type": "text", "parameter_name": "first_name", "text": "Ada Lovelace"},
        {"type": "text", "parameter_name": "item", "text": "kettle"},
    ],
)

# --- no variables at all ----------------------------------------------------

check(
    "a template with no placeholders sends no components",
    build_components(standard(body={"text": "We are open again.", "examples": []}), {}) == [],
)

# --- media header -----------------------------------------------------------

media = standard(
    header={"format": "IMAGE", "text": None, "example": "4::aW1h"},
    body={"text": "Doors open at {{1}}.", "examples": ["9am"]},
)
check("media header is reported as required", required_variables(media)["header"]["media"] is True)
check(
    "a media header with no asset is refused before sending",
    missing_variables(media, {"body": {"1": "9am"}}) == ["image header asset"],
)
link_only = {"header": {"media": "https://cdn.example/a.jpg"}, "body": {"1": "9am"}}
check(
    "a link no longer satisfies the image header requirement",
    missing_variables(media, link_only) == ["image header asset"],
)
sampled = standard(
    header={"format": "IMAGE", "text": None, "example": "https://scontent.whatsapp.net/v/a.jpg"},
    body={"text": "Doors open at {{1}}.", "examples": ["9am"]},
)
check("a template with a sample file makes custom media optional", required_variables(sampled)["header"]["sample"] is True)
check("no custom media is fine when there is a sample", missing_variables(sampled, {"body": {"1": "9am"}}) == [])
check(
    "the sample link is sent when no media is chosen",
    build_components(sampled, {"body": {"1": "9am"}})[0]["parameters"][0]["image"] == {"link": "https://scontent.whatsapp.net/v/a.jpg"},
)
check(
    "custom media wins over the sample",
    build_components(sampled, {"header": {"media_id": "123"}, "body": {"1": "9am"}})[0]["parameters"][0]["image"] == {"id": "123"},
)
handled = standard(
    header={"format": "IMAGE", "text": None, "example": "4::aW1h", "sample_url": "https://scontent.whatsapp.net/v/c.jpg"},
    body={"text": "Doors open at {{1}}.", "examples": ["9am"]},
)
check("a synced sample link makes media optional even with a handle", missing_variables(handled, {"body": {"1": "9am"}}) == [])
check(
    "the synced sample link is what gets sent",
    build_components(handled, {"body": {"1": "9am"}})[0]["parameters"][0]["image"] == {"link": "https://scontent.whatsapp.net/v/c.jpg"},
)
try:
    build_components(media, link_only)
    check("a link is refused when building the message", False)
except MissingValue:
    check("a link is refused when building the message", True)
check(
    "an uploaded media ID satisfies the image header requirement",
    missing_variables(media, {"header": {"media_id": "12345"}, "body": {"1": "9am"}}) == [],
)
components = build_components(media, {"header": {"media_id": "12345", "media": "https://blocked.example/a.jpg"}, "body": {"1": "9am"}})
check(
    "an uploaded image uses only its ID and ignores any link",
    components[0] == {"type": "header", "parameters": [{"type": "image", "image": {"id": "12345"}}]},
)

check("a stored link counts as no file", media_missing(media, link_only))
check("an uploaded file counts as a file", not media_missing(media, {"header": {"media_id": "12345"}}))
now = datetime(2026, 11, 6, tzinfo=timezone.utc)
check("a file can be scheduled 28 days ahead", not media_outlives_upload(media, now + timedelta(days=28), now))
check("a file can't be scheduled past 28 days", media_outlives_upload(media, now + timedelta(days=28, minutes=1), now))
check("sending now has no such limit", not media_outlives_upload(media, None, now))
check(
    "a template with no file can be scheduled further ahead",
    not media_outlives_upload(standard(body={"text": "Hi", "examples": []}), now + timedelta(days=90), now),
)

document = standard(
    header={"format": "DOCUMENT", "text": None, "example": "4::ZG9j"},
    body={"text": "Your invoice for {{1}}.", "examples": ["March"]},
)
components = build_components(document, {"header": {"media_id": "45678"}, "body": {"1": "March"}})
check(
    "an uploaded document with no name still gets a filename",
    components[0]["parameters"][0]["document"] == {"id": "45678", "filename": "document.pdf"},
)
components = build_components(document, {"header": {"media_id": "45678", "filename": "invoice.pdf"}, "body": {"1": "March"}})
check(
    "an uploaded document keeps its filename",
    components[0]["parameters"][0]["document"] == {"id": "45678", "filename": "invoice.pdf"},
)

# --- buttons ----------------------------------------------------------------

buttons = standard(
    body={"text": "Your code is ready, {{1}}.", "examples": ["Ada"]},
    buttons=[
        {"type": "QUICK_REPLY", "text": "Stop"},
        {"type": "URL", "text": "Track", "url": "https://shop.example/o/{{1}}", "example": "https://shop.example/o/123"},
        {"type": "COPY_CODE", "example": "SAVE10"},
    ],
)
required = required_variables(buttons)
check("quick reply needs no value", [b["index"] for b in required["buttons"]] == [1, 2])
check("copy code offers the template example as a default", required["buttons"][1]["default"] == "SAVE10")

components = build_components(buttons, {"body": {"1": "contact.name"}, "buttons": {"1": "A7F2"}}, contact())
check(
    "url button parameter is indexed by button position",
    components[1] == {"type": "button", "sub_type": "url", "index": "1", "parameters": [{"type": "text", "text": "A7F2"}]},
)
check(
    "copy code falls back to the template example",
    components[2] == {"type": "button", "sub_type": "copy_code", "index": "2", "parameters": [{"type": "coupon_code", "coupon_code": "SAVE10"}]},
)

# --- per-recipient failures -------------------------------------------------

try:
    build_components(positional, {"body": {"1": "contact.name", "2": "50%"}}, contact(name=""))
except MissingValue as error:
    check("an empty contact field fails that recipient, named", "body {{1}}" in str(error))
else:
    check("an empty contact field fails that recipient", False)

check(
    "whitespace Meta rejects is collapsed",
    build_components(positional, {"body": {"1": "contact.name", "2": "50%"}}, contact(name="Ada\n  Lovelace"))[0][
        "parameters"
    ][0]["text"]
    == "Ada Lovelace",
)

check(
    "an unknown contact field is caught at create time",
    missing_variables(positional, {"body": {"1": "contact.email", "2": "50%"}}) == ["unknown contact field in contact.email"],
)

check(
    "an unknown contact field in a button is caught too",
    missing_variables(
        buttons, {"body": {"1": "x"}, "buttons": {"1": "contact.email", "2": "SAVE10"}}
    )
    == ["unknown contact field in contact.email"],
)

# --- what cannot be broadcast ----------------------------------------------

check("standard templates are sendable", unsupported_reason(positional) is None)
check("carousels are refused with a reason", "carousel" in (unsupported_reason(standard(type="CAROUSEL")) or ""))
located = standard(header={"format": "LOCATION", "text": None, "example": None})
check("location headers are sendable", unsupported_reason(located) is None)
check(
    "a location header needs numeric coordinates",
    missing_variables(located, {"header": {"latitude": "north"}})
    == ["location latitude (a number)", "location longitude (a number)"],
)
check(
    "a location header becomes a location parameter, blanks dropped",
    build_components(
        located,
        {"header": {"latitude": "12.97", "longitude": " 77.59", "name": "Store", "address": ""}},
    )[0]
    == {
        "type": "header",
        "parameters": [
            {"type": "location", "location": {"latitude": "12.97", "longitude": "77.59", "name": "Store"}}
        ],
    },
)
check(
    "a template with components we cannot read is refused",
    "WhatsApp Manager" in (unsupported_reason({**positional, "unsupported": [{"type": "FLOW"}]}) or ""),
)

shown = {"header": {"format": "TEXT", "text": "Order {{1}}"}, "body": {"text": "Hi {{1}}, order {{2}}. Bye {{ 1 }}"},
         "footer": {"text": "Thanks"}}
check(
    "the inbox sees the text as sent: header, body and footer filled in",
    render_text(shown, build_components(shown, {"header": {"1": "#7"}, "body": {"1": "contact.name", "2": "A-1"}}, contact()))
    == "Order #7\n\nHi Ada Lovelace, order A-1. Bye Ada Lovelace\n\nThanks",
)
check("a media header shows as its kind", render_text({"header": {"format": "IMAGE"}, "body": {"text": "Hi"}}, []) == "[image]\n\nHi")

print("\nAll broadcast payload checks passed.")
sys.exit(0)

"""Check template mapper round trips to prevent phantom sync drift for every template type. Run:
python -m tests.templates.test_meta_payload."""

import sys

from pydantic import ValidationError

from app.utils.template_payload import (
    from_meta_components,
    merge_media_handles,
    without_sample_url,
    to_meta_components,
    to_stored_components,
)
from app.schemas.templates import TemplateCreate

BASE = {"name": "t", "language": "en_US"}

CASES = {
    "standard": {
        **BASE,
        "category": "UTILITY",
        "header": {"format": "TEXT", "text": "Order {{1}} update", "example": "A1"},
        "body": {
            "text": "Hi {{1}}, order {{2}} shipped.",
            "examples": ["Sid", "A1"],
        },
        "footer": {"text": "Sent via OpenPing"},
        "buttons": [
            {"type": "QUICK_REPLY", "text": "Thanks"},
            {
                "type": "URL",
                "text": "Track",
                "url": "https://x.test/{{1}}",
                "example": "https://x.test/A1",
            },
            {"type": "PHONE_NUMBER", "text": "Call", "phone_number": "+15550100"},
        ],
    },
    "standard_named": {
        **BASE,
        "category": "MARKETING",
        "parameter_format": "NAMED",
        "body": {
            "text": "Hi {{first_name}}, use {{code}} today.",
            "examples": ["Sid", "SAVE20"],
        },
        "buttons": [{"type": "COPY_CODE", "example": "SAVE20"}],
    },
    "standard_media": {
        **BASE,
        "category": "MARKETING",
        "header": {"format": "IMAGE", "example": "4::aW1h"},
        "body": {"text": "New drop is live.", "examples": []},
    },
    "authentication_copy_code": {
        **BASE,
        "category": "AUTHENTICATION",
        "template_type": "AUTHENTICATION",
        "authentication": {
            "otp_type": "COPY_CODE",
            "add_security_recommendation": True,
            "code_expiration_minutes": 5,
        },
    },
    "authentication_zero_tap": {
        **BASE,
        "category": "AUTHENTICATION",
        "template_type": "AUTHENTICATION",
        "authentication": {
            "otp_type": "ZERO_TAP",
            "button_text": "Autofill",
            "autofill_text": "Autofill",
            "zero_tap_terms_accepted": True,
            "supported_apps": [
                {"package_name": "com.example.app", "signature_hash": "K8a1bC+dE=="}
            ],
        },
    },
    "carousel": {
        **BASE,
        "category": "MARKETING",
        "template_type": "CAROUSEL",
        "body": {"text": "Our new range, tap to browse.", "examples": []},
        "carousel": [
            {
                "header": {"format": "IMAGE", "example": "4::a"},
                "body": {"text": "Card one copy.", "examples": []},
                "buttons": [{"type": "QUICK_REPLY", "text": "More"}],
            },
            {
                "header": {"format": "IMAGE", "example": "4::b"},
                "body": {"text": "Card two copy.", "examples": []},
                "buttons": [{"type": "QUICK_REPLY", "text": "More"}],
            },
        ],
    },
    "limited_time_offer": {
        **BASE,
        "category": "MARKETING",
        "template_type": "LIMITED_TIME_OFFER",
        "header": {"format": "IMAGE", "example": "4::a"},
        "body": {"text": "Ends soon.", "examples": []},
        "limited_time_offer": {"text": "Expiring offer", "has_expiration": True},
        "buttons": [{"type": "COPY_CODE", "example": "SAVE20"}],
    },
    "catalog": {
        **BASE,
        "category": "MARKETING",
        "template_type": "CATALOG",
        "body": {"text": "Browse the full range.", "examples": []},
        "footer": {"text": "Tap to open"},
    },
    "mpm": {
        **BASE,
        "category": "MARKETING",
        "template_type": "MPM",
        "header": {"format": "TEXT", "text": "This week's picks"},
        "body": {"text": "Hand-picked for you.", "examples": []},
    },
    "spm": {
        **BASE,
        "category": "MARKETING",
        "template_type": "SPM",
        "body": {"text": "Back in stock.", "examples": []},
    },
    "flow_and_voice_call": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Book a slot or call us.", "examples": []},
        "buttons": [
            {"type": "QUICK_REPLY", "text": "Later"},
            {
                "type": "FLOW",
                "text": "Book now",
                "flow_id": "12345",
                "flow_action": "NAVIGATE",
                "navigate_screen": "START",
            },
            {"type": "VOICE_CALL", "text": "Call us"},
        ],
    },
    "call_permission_request": {
        **BASE,
        "category": "UTILITY",
        "template_type": "CALL_PERMISSION_REQUEST",
        "body": {"text": "May we call you about your order?", "examples": []},
    },
}

# Payloads Meta rejects; catching them here is the whole point of the schema.
REJECTED = {
    "auth category without auth type": {
        **BASE,
        "category": "AUTHENTICATION",
        "body": {"text": "Your code is 123.", "examples": []},
    },
    "auth type without auth category": {
        **BASE,
        "category": "UTILITY",
        "template_type": "AUTHENTICATION",
        "authentication": {"otp_type": "COPY_CODE"},
    },
    "one-tap without a registered app": {
        **BASE,
        "category": "AUTHENTICATION",
        "template_type": "AUTHENTICATION",
        "authentication": {"otp_type": "ONE_TAP"},
    },
    "zero-tap without accepting the terms": {
        **BASE,
        "category": "AUTHENTICATION",
        "template_type": "AUTHENTICATION",
        "authentication": {
            "otp_type": "ZERO_TAP",
            "supported_apps": [
                {"package_name": "com.example.app", "signature_hash": "abcdefghijk"}
            ],
        },
    },
    "carousel with one card": {
        **BASE,
        "category": "MARKETING",
        "template_type": "CAROUSEL",
        "body": {"text": "Browse.", "examples": []},
        "carousel": [{"header": {"format": "IMAGE", "example": "4::a"}}],
    },
    "carousel cards with mismatched components": {
        **BASE,
        "category": "MARKETING",
        "template_type": "CAROUSEL",
        "body": {"text": "Browse.", "examples": []},
        "carousel": [
            {
                "header": {"format": "IMAGE", "example": "4::a"},
                "body": {"text": "One.", "examples": []},
            },
            {"header": {"format": "IMAGE", "example": "4::b"}},
        ],
    },
    "carousel marked as utility": {
        **BASE,
        "category": "UTILITY",
        "template_type": "CAROUSEL",
        "body": {"text": "Browse.", "examples": []},
        "carousel": [
            {"header": {"format": "IMAGE", "example": "4::a"}},
            {"header": {"format": "IMAGE", "example": "4::b"}},
        ],
    },
    "limited-time offer with a footer": {
        **BASE,
        "category": "MARKETING",
        "template_type": "LIMITED_TIME_OFFER",
        "body": {"text": "Ends soon.", "examples": []},
        "footer": {"text": "nope"},
        "limited_time_offer": {"text": "Expiring", "has_expiration": True},
    },
    "call permission request with buttons": {
        **BASE,
        "category": "UTILITY",
        "template_type": "CALL_PERMISSION_REQUEST",
        "body": {"text": "May we call you?", "examples": []},
        "buttons": [{"type": "QUICK_REPLY", "text": "Sure"}],
    },
    "quick replies split by another button": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Hello there.", "examples": []},
        "buttons": [
            {"type": "QUICK_REPLY", "text": "A"},
            {"type": "PHONE_NUMBER", "text": "Call", "phone_number": "+15550001"},
            {"type": "QUICK_REPLY", "text": "B"},
        ],
    },
    "copy code over 15 characters": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Your coupon.", "examples": []},
        "buttons": [{"type": "COPY_CODE", "example": "X" * 16}],
    },
    "flow navigate without a screen": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Hello there.", "examples": []},
        "buttons": [{"type": "FLOW", "text": "Go", "flow_id": "1"}],
    },
    "named and positional variables mixed": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Hi {{1}} and {{name}}, hello.", "examples": ["a", "b"]},
    },
    "named variables under a positional format": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Hi {{first_name}}, hello.", "examples": ["Sid"]},
    },
    "body variable with no example": {
        **BASE,
        "category": "MARKETING",
        "body": {"text": "Hi {{1}}, hello.", "examples": []},
    },
    "image header with no media handle": {
        **BASE,
        "category": "MARKETING",
        "header": {"format": "IMAGE"},
        "body": {"text": "Hello there.", "examples": []},
    },
    "spm body over 160 characters": {
        **BASE,
        "category": "MARKETING",
        "template_type": "SPM",
        "body": {"text": "x" * 161, "examples": []},
    },
}


def main() -> int:
    failures = []

    for label, payload in CASES.items():
        template = TemplateCreate(**payload)
        stored = to_stored_components(template)
        round_tripped = from_meta_components(to_meta_components(template))
        if stored != round_tripped:
            failures.append(f"{label}: stored={stored!r} round_tripped={round_tripped!r}")
        elif stored["type"] != payload.get("template_type", "STANDARD"):
            failures.append(f"{label}: type detected as {stored['type']!r}")

    for label, payload in REJECTED.items():
        try:
            TemplateCreate(**payload)
        except ValidationError:
            continue
        failures.append(f"accepted a payload Meta rejects: {label}")

    # Meta re-signs header CDN URLs on every read; that alone must not look like an edit.
    cdn = "https://scontent.whatsapp.net/v/a.jpg?_nc_gid="
    merged = merge_media_handles(
        {"header": {"format": "IMAGE", "example": cdn + "new"}},
        {"header": {"format": "IMAGE", "example": cdn + "old"}},
    )
    if merged["header"]["example"] != cdn + "old":
        failures.append("re-signed header URL counted as a change")
    moved = merge_media_handles(
        {"header": {"format": "IMAGE", "example": "https://scontent.whatsapp.net/v/b.jpg"}},
        {"header": {"format": "IMAGE", "example": cdn + "old"}},
    )
    if moved["header"]["example"] != "https://scontent.whatsapp.net/v/b.jpg":
        failures.append("a replaced header image kept the old URL")

    # Meta's link is kept beside the upload handle, so sends and previews can use the file.
    kept = merge_media_handles(
        {"header": {"format": "IMAGE", "example": cdn + "new"}},
        {"header": {"format": "IMAGE", "example": "4::aW1h"}},
    )
    if kept["header"] != {"format": "IMAGE", "example": "4::aW1h", "sample_url": cdn + "new"}:
        failures.append(f"sample link not saved beside the handle: {kept['header']}")
    if without_sample_url(kept) != {"header": {"format": "IMAGE", "example": "4::aW1h"}}:
        failures.append("a re-signed sample link counted as an edit")

    for line in failures:
        print("FAIL", line)
    print(
        f"{len(CASES)} round trips, {len(REJECTED)} rejections, "
        f"{len(failures)} failure(s)"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

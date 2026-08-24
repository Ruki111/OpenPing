"""Translate the stored template shape into Meta's `components` array.

Our schema keeps header/body/footer/buttons as named fields because that is
how the builder UI thinks about them; Meta wants a flat, typed list with
example values nested per component.
"""

from modules.templates.schemas import TemplateCreate, variable_indexes

_MEDIA_FORMATS = {"IMAGE", "VIDEO", "DOCUMENT"}


def _header_component(header) -> dict | None:
    if header is None:
        return None

    component: dict = {"type": "HEADER", "format": header.format}

    if header.format == "TEXT":
        component["text"] = header.text
        if variable_indexes(header.text):
            component["example"] = {"header_text": [header.example]}
    elif header.format in _MEDIA_FORMATS:
        component["example"] = {"header_handle": [header.example]}
    # LOCATION headers carry no text or example.

    return component


def _body_component(body) -> dict:
    component: dict = {"type": "BODY", "text": body.text}
    if variable_indexes(body.text):
        # body_text is a list of example *sets*, hence the nested list.
        component["example"] = {"body_text": [list(body.examples)]}
    return component


def _button_component(button) -> dict:
    if button.type == "QUICK_REPLY":
        return {"type": "QUICK_REPLY", "text": button.text}

    if button.type == "URL":
        component = {"type": "URL", "text": button.text, "url": button.url}
        if variable_indexes(button.url):
            component["example"] = [button.example]
        return component

    if button.type == "PHONE_NUMBER":
        return {
            "type": "PHONE_NUMBER",
            "text": button.text,
            "phone_number": button.phone_number,
        }

    return {"type": "COPY_CODE", "example": button.example}


def to_meta_components(body: TemplateCreate) -> list[dict]:
    components: list[dict] = []

    header = _header_component(body.header)
    if header:
        components.append(header)

    components.append(_body_component(body.body))

    if body.footer:
        components.append({"type": "FOOTER", "text": body.footer.text})

    if body.buttons:
        components.append(
            {
                "type": "BUTTONS",
                "buttons": [_button_component(button) for button in body.buttons],
            }
        )

    return components


def to_stored_components(body: TemplateCreate) -> dict:
    """The denormalized JSONB blob we keep alongside the Meta payload."""
    return {
        "header": body.header.model_dump() if body.header else None,
        "body": body.body.model_dump(),
        "footer": body.footer.model_dump() if body.footer else None,
        "buttons": [button.model_dump() for button in body.buttons],
    }


# --- Meta -> stored ---------------------------------------------------------
#
# The inverse of to_meta_components, used when sync pulls down a template that
# was created or edited outside OpenPing.
#
# The key sets below must match what to_stored_components produces EXACTLY.
# Sync detects drift by comparing this output against the stored blob, so a
# single extra or missing key would make every locally created template report
# drift on every sync, forever.

_KNOWN_HEADER_FORMATS = {"TEXT", "IMAGE", "VIDEO", "DOCUMENT", "LOCATION"}


def _first(value):
    """Meta wraps single examples in a list; our shape stores a bare value."""
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _named_examples(entries) -> list[str]:
    """Named parameters arrive as [{param_name, example}, ...]."""
    if not isinstance(entries, list):
        return []
    return [entry.get("example") for entry in entries if isinstance(entry, dict)]


def _header_from_meta(component: dict) -> dict | None:
    fmt = component.get("format")
    if fmt not in _KNOWN_HEADER_FORMATS:
        return None

    example = component.get("example") or {}

    if fmt == "TEXT":
        value = _first(example.get("header_text"))
        if value is None:
            named = _named_examples(example.get("header_text_named_params"))
            value = named[0] if named else None
        return {"format": fmt, "text": component.get("text"), "example": value}

    if fmt in _MEDIA_FORMATS:
        return {
            "format": fmt,
            "text": None,
            "example": _first(example.get("header_handle")),
        }

    # LOCATION carries neither text nor example.
    return {"format": fmt, "text": None, "example": None}


def _body_from_meta(component: dict) -> dict:
    example = component.get("example") or {}
    raw = example.get("body_text")

    examples: list = []
    if isinstance(raw, list) and raw:
        # Canonically [[a, b]], but Meta has shipped a flat [a, b] too.
        examples = list(raw[0]) if isinstance(raw[0], list) else list(raw)
    else:
        examples = _named_examples(example.get("body_text_named_params"))

    # AUTHENTICATION bodies are a flag (add_security_recommendation) with no
    # text at all, so this must never assume the key exists.
    return {"text": component.get("text") or "", "examples": examples}


def _button_from_meta(button: dict) -> dict | None:
    btype = button.get("type")

    if btype == "QUICK_REPLY":
        return {"type": btype, "text": button.get("text")}

    if btype == "URL":
        return {
            "type": btype,
            "text": button.get("text"),
            "url": button.get("url"),
            "example": _first(button.get("example")),
        }

    if btype == "PHONE_NUMBER":
        return {
            "type": btype,
            "text": button.get("text"),
            "phone_number": button.get("phone_number"),
        }

    if btype == "COPY_CODE":
        # Deliberately no "text": CopyCodeButton has no such field. Meta often
        # echoes one back, and keeping it would be permanent phantom drift.
        return {"type": btype, "example": _first(button.get("example"))}

    # OTP / FLOW / CATALOG / MPM / VOICE_CALL. These must never reach the
    # stored buttons list — the builder does BUTTON_ICONS[button.type] and an
    # unknown type renders undefined, which blanks the whole page.
    return None


def from_meta_components(components: list[dict]) -> dict:
    """Convert Meta's components array into our stored shape.

    Anything we cannot model is collected under "unsupported" rather than
    dropped or half-mapped, so one exotic template cannot break a whole sync.
    That key is omitted when empty so locally created rows never gain a key
    they did not have.
    """
    stored: dict = {
        "header": None,
        "body": {"text": "", "examples": []},
        "footer": None,
        "buttons": [],
    }
    unsupported: list = []
    seen: set[str] = set()

    for component in components or []:
        ctype = str(component.get("type") or "").upper()

        if ctype == "HEADER" and ctype not in seen:
            mapped = _header_from_meta(component)
            if mapped is None:
                unsupported.append(component)
            else:
                stored["header"] = mapped
                seen.add(ctype)

        elif ctype == "BODY" and ctype not in seen:
            stored["body"] = _body_from_meta(component)
            seen.add(ctype)
            if "text" not in component:
                # Keep the original around; it carries the auth flags.
                unsupported.append(component)

        elif ctype == "FOOTER" and ctype not in seen:
            if component.get("text") is None:
                # e.g. {"type": "FOOTER", "code_expiration_minutes": 10}
                unsupported.append(component)
            else:
                stored["footer"] = {"text": component["text"]}
                seen.add(ctype)

        elif ctype == "BUTTONS":
            for button in component.get("buttons") or []:
                mapped = _button_from_meta(button)
                if mapped is None:
                    unsupported.append(button)
                else:
                    stored["buttons"].append(mapped)

        else:
            # Unknown type, or a duplicate HEADER/BODY/FOOTER.
            unsupported.append(component)

    if unsupported:
        stored["unsupported"] = unsupported
    return stored

"""Translate stored header/body/footer/buttons to Meta's typed components. Local type names
select builder forms; Meta infers types from component shape."""

from app.schemas.templates import TemplateCreate, variable_tokens

_MEDIA_FORMATS = {"IMAGE", "VIDEO", "DOCUMENT"}

# Meta-generated buttons are implied by template type; omit them from stored buttons to avoid
# duplicate state.
_FIXED_BUTTONS = {
    "CATALOG": {"type": "CATALOG", "text": "View catalog"},
    "MPM": {"type": "MPM", "text": "View items"},
    "SPM": {"type": "SPM", "text": "View"},
}
_FIXED_BUTTON_TYPES = frozenset(_FIXED_BUTTONS)

_OTP_PRIORITY = ("ZERO_TAP", "ONE_TAP", "COPY_CODE")


def _example(tokens: list[str], examples: list[str], parameter_format: str, key: str) -> dict:
    """Meta's two example encodings, one per parameter format."""
    if parameter_format == "NAMED":
        return {
            f"{key}_named_params": [
                {"param_name": name, "example": value}
                for name, value in zip(tokens, examples)
            ]
        }
    # body_text is a list of example *sets*, hence the nested list; header_text
    # is a flat list because a header only ever has one variable.
    return {key: [list(examples)] if key == "body_text" else list(examples)}


def _header_component(header, parameter_format: str) -> dict | None:
    if header is None:
        return None

    component: dict = {"type": "HEADER", "format": header.format}

    if header.format == "TEXT":
        component["text"] = header.text
        tokens = variable_tokens(header.text)
        if tokens:
            component["example"] = _example(
                tokens, [header.example], parameter_format, "header_text"
            )
    elif header.format in _MEDIA_FORMATS:
        component["example"] = {"header_handle": [header.example]}
    # LOCATION and PRODUCT headers carry no text or example.

    return component


def _body_component(body, parameter_format: str) -> dict:
    component: dict = {"type": "BODY", "text": body.text}
    tokens = variable_tokens(body.text)
    if tokens:
        component["example"] = _example(
            tokens, body.examples, parameter_format, "body_text"
        )
    return component


def _button_component(button) -> dict:
    if button.type == "QUICK_REPLY":
        return {"type": "QUICK_REPLY", "text": button.text}

    if button.type == "URL":
        component = {"type": "URL", "text": button.text, "url": button.url}
        if variable_tokens(button.url):
            component["example"] = [button.example]
        return component

    if button.type == "PHONE_NUMBER":
        return {
            "type": "PHONE_NUMBER",
            "text": button.text,
            "phone_number": button.phone_number,
        }

    if button.type == "FLOW":
        component = {
            "type": "FLOW",
            "text": button.text,
            "flow_id": button.flow_id,
            "flow_action": button.flow_action.lower(),
        }
        if button.navigate_screen:
            component["navigate_screen"] = button.navigate_screen
        return component

    if button.type == "VOICE_CALL":
        return {"type": "VOICE_CALL", "text": button.text}

    return {"type": "COPY_CODE", "example": button.example}


def _otp_button(otp_type: str, authentication) -> dict:
    button: dict = {"type": "OTP", "otp_type": otp_type}
    if authentication.button_text:
        button["text"] = authentication.button_text
    if otp_type != "COPY_CODE":
        if authentication.autofill_text:
            button["autofill_text"] = authentication.autofill_text
        button["supported_apps"] = [
            app.model_dump() for app in authentication.supported_apps
        ]
    if otp_type == "ZERO_TAP":
        button["zero_tap_terms_accepted"] = True
    return button


def _authentication_components(authentication) -> list[dict]:
    """Meta generates authentication copy from body flags, footer expiry, and the OTP button;
    authored text is invalid."""
    components: list[dict] = [
        {
            "type": "BODY",
            "add_security_recommendation": authentication.add_security_recommendation,
        }
    ]
    if authentication.code_expiration_minutes is not None:
        components.append(
            {
                "type": "FOOTER",
                "code_expiration_minutes": authentication.code_expiration_minutes,
            }
        )

    # Send exactly one OTP button; WhatsApp supplies zero-tap's copy-code fallback itself.
    components.append(
        {
            "type": "BUTTONS",
            "buttons": [_otp_button(authentication.otp_type, authentication)],
        }
    )
    return components


def _card_components(card, parameter_format: str) -> dict:
    components: list[dict] = [_header_component(card.header, parameter_format)]
    if card.body:
        components.append(_body_component(card.body, parameter_format))

    buttons = [_button_component(button) for button in card.buttons]
    if not buttons and card.header.format == "PRODUCT":
        # Product cards require exactly one URL or in-app View button; Meta rejects cards without
        # one.
        buttons = [dict(_FIXED_BUTTONS["SPM"])]
    if buttons:
        components.append({"type": "BUTTONS", "buttons": buttons})

    return {"components": components}


def to_meta_components(body: TemplateCreate) -> list[dict]:
    template_type = body.template_type
    parameter_format = body.parameter_format

    if template_type == "AUTHENTICATION":
        return _authentication_components(body.authentication)

    components: list[dict] = []

    header = _header_component(body.header, parameter_format)
    if header:
        components.append(header)
    elif template_type == "SPM":
        # The card image, title and price come from the catalog entry.
        components.append({"type": "HEADER", "format": "PRODUCT"})

    if template_type == "LIMITED_TIME_OFFER":
        components.append(
            {
                "type": "LIMITED_TIME_OFFER",
                "limited_time_offer": body.limited_time_offer.model_dump(),
            }
        )

    components.append(_body_component(body.body, parameter_format))

    if body.footer:
        components.append({"type": "FOOTER", "text": body.footer.text})

    if template_type == "CALL_PERMISSION_REQUEST":
        components.append({"type": "CALL_PERMISSION_REQUEST"})

    buttons = [_button_component(button) for button in body.buttons]
    fixed = _FIXED_BUTTONS.get(template_type)
    if fixed:
        buttons.append(dict(fixed))
    if buttons:
        components.append({"type": "BUTTONS", "buttons": buttons})

    if template_type == "CAROUSEL":
        components.append(
            {
                "type": "CAROUSEL",
                "cards": [
                    _card_components(card, parameter_format) for card in body.carousel
                ],
            }
        )

    return components


def to_stored_components(body: TemplateCreate) -> dict:
    """The denormalized JSONB blob we keep alongside the Meta payload."""
    return {
        "type": body.template_type,
        "header": body.header.model_dump() if body.header else None,
        "body": body.body.model_dump() if body.body else {"text": "", "examples": []},
        "footer": body.footer.model_dump() if body.footer else None,
        "buttons": [button.model_dump() for button in body.buttons],
        "authentication": (
            body.authentication.model_dump() if body.authentication else None
        ),
        "carousel": [card.model_dump() for card in body.carousel],
        "limited_time_offer": (
            body.limited_time_offer.model_dump() if body.limited_time_offer else None
        ),
    }


# Keep inverse mapping keys identical to to_stored_components to avoid phantom sync drift;
# test_meta_payload.py checks the round trip.

_KNOWN_HEADER_FORMATS = {"TEXT", "IMAGE", "VIDEO", "DOCUMENT", "LOCATION", "PRODUCT"}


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

    # LOCATION and PRODUCT carry neither text nor example.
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

    if btype == "FLOW":
        return {
            "type": btype,
            "text": button.get("text"),
            "flow_id": str(button.get("flow_id") or ""),
            "flow_action": str(button.get("flow_action") or "NAVIGATE").upper(),
            "navigate_screen": button.get("navigate_screen"),
        }

    if btype == "VOICE_CALL":
        return {"type": btype, "text": button.get("text")}

    # Exclude OTP/catalog/product buttons from the builder's list; _detect_type handles them, and
    # unknown buttons break rendering.
    return None


def _supported_apps_from_meta(entries) -> list[dict]:
    if not isinstance(entries, list):
        return []
    return [
        {
            "package_name": entry.get("package_name"),
            "signature_hash": entry.get("signature_hash"),
        }
        for entry in entries
        if isinstance(entry, dict)
    ]


def _authentication_from_meta(components: list[dict]) -> dict:
    """Rebuild the OTP options from the three components Meta splits them over."""
    otp_buttons: list[dict] = []
    add_security_recommendation = False
    code_expiration_minutes = None

    for component in components or []:
        ctype = str(component.get("type") or "").upper()
        if ctype == "BODY":
            add_security_recommendation = bool(
                component.get("add_security_recommendation")
            )
        elif ctype == "FOOTER":
            code_expiration_minutes = component.get("code_expiration_minutes")
        elif ctype == "BUTTONS":
            otp_buttons += [
                button
                for button in component.get("buttons") or []
                if str(button.get("type") or "").upper() == "OTP"
            ]

    # Zero-tap ships alongside its own fallbacks; the most capable button
    # present is the one the business actually chose.
    by_type = {str(b.get("otp_type") or "COPY_CODE").upper(): b for b in otp_buttons}
    otp_type = next((t for t in _OTP_PRIORITY if t in by_type), "COPY_CODE")
    primary = by_type.get(otp_type, {})

    return {
        "otp_type": otp_type,
        "button_text": primary.get("text"),
        "autofill_text": primary.get("autofill_text"),
        "add_security_recommendation": add_security_recommendation,
        "code_expiration_minutes": code_expiration_minutes,
        "supported_apps": _supported_apps_from_meta(primary.get("supported_apps")),
        "zero_tap_terms_accepted": bool(primary.get("zero_tap_terms_accepted")),
    }


def _card_from_meta(card: dict) -> dict:
    stored: dict = {"header": None, "body": None, "buttons": []}
    for component in card.get("components") or []:
        ctype = str(component.get("type") or "").upper()
        if ctype == "HEADER" and stored["header"] is None:
            stored["header"] = _header_from_meta(component)
        elif ctype == "BODY" and stored["body"] is None:
            stored["body"] = _body_from_meta(component)
        elif ctype == "BUTTONS":
            for button in component.get("buttons") or []:
                mapped = _button_from_meta(button)
                if mapped is not None:
                    stored["buttons"].append(mapped)
    return stored


def _is_upload_handle(value) -> bool:
    """A Resumable Upload handle, as opposed to a link to the live asset."""
    return isinstance(value, str) and not value.lower().startswith(("http://", "https://"))


def without_sample_url(components: dict | None) -> dict | None:
    """Components minus the header's sample link, which Meta re-signs on every read."""
    if not isinstance(components, dict) or not isinstance(components.get("header"), dict):
        return components
    header = {k: v for k, v in components["header"].items() if k != "sample_url"}
    return {**components, "header": header}


def merge_media_handles(mapped: dict, stored: dict | None) -> dict:
    """Preserve uploaded handles when Meta returns CDN URLs; those URLs cannot be resubmitted as
    header handles."""
    if not isinstance(stored, dict):
        return mapped

    def keep(new: dict | None, old) -> None:
        if not isinstance(new, dict):
            return
        # Meta's link to the approved file; the handle below stays for resubmitting edits.
        if isinstance(new.get("example"), str) and not _is_upload_handle(new["example"]):
            new["sample_url"] = new["example"]
        if not isinstance(old, dict):
            return
        if new.get("format") != old.get("format"):
            return
        fresh, saved = new.get("example"), old.get("example")
        if _is_upload_handle(fresh) or not isinstance(saved, str):
            return
        # Meta re-signs CDN URLs on every read; the same asset must not count as a change.
        same_asset = isinstance(fresh, str) and fresh.split("?")[0] == saved.split("?")[0]
        if _is_upload_handle(saved) or same_asset:
            new["example"] = saved

    keep(mapped.get("header"), stored.get("header"))

    stored_cards = stored.get("carousel") or []
    for index, card in enumerate(mapped.get("carousel") or []):
        if index < len(stored_cards) and isinstance(stored_cards[index], dict):
            keep(card.get("header"), stored_cards[index].get("header"))

    return mapped


def _detect_type(components: list[dict]) -> str:
    """Name the shape Meta sent us. Order matters: the first match wins."""
    button_types = set()
    for component in components or []:
        ctype = str(component.get("type") or "").upper()
        if ctype in {"CAROUSEL", "LIMITED_TIME_OFFER", "CALL_PERMISSION_REQUEST"}:
            return ctype
        if ctype == "BUTTONS":
            button_types |= {
                str(button.get("type") or "").upper()
                for button in component.get("buttons") or []
            }

    if "OTP" in button_types:
        return "AUTHENTICATION"
    for fixed in _FIXED_BUTTONS:
        if fixed in button_types:
            return fixed
    return "STANDARD"


def from_meta_components(components: list[dict]) -> dict:
    """Convert Meta components to stored shape, collecting unmodeled input under unsupported;
    omit that key when empty."""
    template_type = _detect_type(components)

    stored: dict = {
        "type": template_type,
        "header": None,
        "body": {"text": "", "examples": []},
        "footer": None,
        "buttons": [],
        "authentication": (
            _authentication_from_meta(components)
            if template_type == "AUTHENTICATION"
            else None
        ),
        "carousel": [],
        "limited_time_offer": None,
    }

    if template_type == "AUTHENTICATION":
        # Every component of an auth template folded into `authentication`
        # above; re-reading them here would double-count.
        return stored

    unsupported: list = []
    seen: set[str] = set()

    for component in components or []:
        ctype = str(component.get("type") or "").upper()

        if ctype == "HEADER" and ctype not in seen:
            mapped = _header_from_meta(component)
            if mapped is None:
                unsupported.append(component)
            else:
                seen.add(ctype)
                # SPM's PRODUCT header is implied by type; storing it separately would cause sync
                # drift.
                if not (template_type == "SPM" and mapped["format"] == "PRODUCT"):
                    stored["header"] = mapped

        elif ctype == "BODY" and ctype not in seen:
            stored["body"] = _body_from_meta(component)
            seen.add(ctype)

        elif ctype == "FOOTER" and ctype not in seen:
            if component.get("text") is None:
                unsupported.append(component)
            else:
                stored["footer"] = {"text": component["text"]}
                seen.add(ctype)

        elif ctype == "BUTTONS":
            for button in component.get("buttons") or []:
                if str(button.get("type") or "").upper() in _FIXED_BUTTON_TYPES:
                    continue  # implied by `type`
                mapped = _button_from_meta(button)
                if mapped is None:
                    unsupported.append(button)
                else:
                    stored["buttons"].append(mapped)

        elif ctype == "CAROUSEL":
            stored["carousel"] = [
                _card_from_meta(card) for card in component.get("cards") or []
            ]

        elif ctype == "LIMITED_TIME_OFFER":
            offer = component.get("limited_time_offer") or {}
            stored["limited_time_offer"] = {
                "text": offer.get("text") or "",
                "has_expiration": bool(offer.get("has_expiration")),
            }

        elif ctype == "CALL_PERMISSION_REQUEST":
            continue  # implied by `type`

        else:
            # Unknown type, or a duplicate HEADER/BODY/FOOTER.
            unsupported.append(component)

    if unsupported:
        stored["unsupported"] = unsupported
    return stored

"""Turn a stored template plus a variable mapping into a send-time payload.

Two different `components` arrays exist in this codebase and they are not the
same thing:

  modules/templates/meta_payload.py  builds the array that *defines* a template
                                     — text with {{1}} in it, plus examples.
  this module                        builds the array that *fills* one in when
                                     it is sent — the actual values, in Meta's
                                     header/body/button parameter shape.

Nothing here stores anything new. Whether a template uses positional or named
parameters is decided by looking at its own placeholders, because that is the
only thing `parameter_name` depends on.
"""

import re

from modules.templates.schemas import variable_tokens

# Only STANDARD templates can be broadcast today. The rest each need send-time
# parameters this has no way to collect: a carousel needs per-card media and
# body values, a limited-time offer needs an expiration timestamp, and the
# catalog/product types need a catalog id and product retailer ids.
# ponytail: one shape, because a marketing broadcast is a standard template in
# practice. Add a type here together with the UI that collects its parameters —
# accepting it without that just moves the failure to Meta.
SUPPORTED_TYPES = {"STANDARD"}

# Header format -> the parameter type Meta wants for it.
MEDIA_FORMATS = {"IMAGE": "image", "VIDEO": "video", "DOCUMENT": "document"}

# Contact columns a variable may be bound to. `phone` is the resolved digits.
CONTACT_FIELDS = ("name", "phone", "instagram_username", "facebook_user_id")
_CONTACT_PREFIX = "contact."

# Meta rejects a text parameter containing a newline, a tab, or more than four
# consecutive spaces. A contact name pasted out of a spreadsheet carries all
# three, and one bad name would otherwise fail that recipient for no reason a
# user could act on.
_WHITESPACE = re.compile(r"\s+")


class MissingValue(Exception):
    """A variable resolved to nothing for this particular recipient."""


def phone_digits(phone: dict | None) -> str:
    """Contact.phone ({country_code, number}) as Meta's `to` field wants it.

    Digits only, country code first. Meta accepts a leading +, but stripping
    everything is also what makes two spellings of the same number dedupe.

    Deliberately a plain concatenation. This used to drop the country code
    whenever the national number happened to begin with the same digits, to
    repair a sheet that had doubled it up — but Italian mobiles start 39x
    under country code 39, and Kazakh ones 7xx under 7, so it silently
    rewrote correct numbers into different, real ones. A doubled country code
    fails loudly at Meta as one visible per-recipient error; a rewritten one
    messages a stranger and bills for it.
    """
    if not isinstance(phone, dict):
        return ""
    country = re.sub(r"\D", "", str(phone.get("country_code") or ""))
    number = re.sub(r"\D", "", str(phone.get("number") or ""))
    return f"{country}{number}"


def is_named(tokens: list[str]) -> bool:
    """Named unless the placeholders are numbers.

    `parameter_format` is not stored on the template — it does not need to be.
    A template's own placeholders say which it is, and schemas.py already
    refuses to let the two styles be mixed.
    """
    return bool(tokens) and not tokens[0].isdigit()


def _clean(value: str) -> str:
    return _WHITESPACE.sub(" ", str(value)).strip()


def _text_param(token: str, value: str) -> dict:
    param: dict = {"type": "text", "text": value}
    if not token.isdigit():
        param["parameter_name"] = token
    return param


def _resolve(spec, contact, label: str, fields: dict | None = None) -> str:
    """A mapping entry resolved for one recipient.

    `contact.<field>` reads the recipient: the upload's row for them first
    (`fields`, what this file said), then the contact itself. Anything else is
    a literal that every recipient gets.
    """
    spec = "" if spec is None else str(spec)
    if spec.startswith(_CONTACT_PREFIX):
        field = spec[len(_CONTACT_PREFIX) :]
        if contact is None:
            raise MissingValue(f"{label} needs a contact")
        if fields and fields.get(field):
            raw = fields[field]
        elif field == "phone":
            raw = phone_digits(contact.phone)
        else:
            raw = getattr(contact, field, None) if field in CONTACT_FIELDS else None
        value = _clean(raw or "")
    else:
        value = _clean(spec)

    if not value:
        raise MissingValue(f"{label} has no value for this contact")
    return value


# --- what the UI has to collect --------------------------------------------


def unsupported_reason(stored: dict | None) -> str | None:
    """Why this template cannot be broadcast, or None if it can."""
    stored = stored or {}
    template_type = stored.get("type") or "STANDARD"

    if template_type not in SUPPORTED_TYPES:
        label = template_type.replace("_", " ").lower()
        return (
            f"OpenPing cannot broadcast {label} templates yet — they need "
            "send-time parameters (cards, offers or catalog products) that "
            "the broadcast form does not collect."
        )

    if stored.get("unsupported"):
        return (
            "This template uses components OpenPing cannot read. Edit it in "
            "WhatsApp Manager and press Sync."
        )

    return None


def required_variables(stored: dict | None) -> dict:
    """Every value the sender will need, in a shape the form can render.

    Derived here rather than in the frontend so the placeholder rules live in
    exactly one place — the frontend asks the API what to collect.
    """
    stored = stored or {}
    header = stored.get("header") or {}
    header_format = header.get("format")
    header_tokens = (
        variable_tokens(header.get("text") or "") if header_format == "TEXT" else []
    )
    body_tokens = variable_tokens((stored.get("body") or {}).get("text") or "")

    buttons = []
    for index, button in enumerate(stored.get("buttons") or []):
        btype = button.get("type")
        if btype == "URL" and variable_tokens(button.get("url") or ""):
            buttons.append(
                {
                    "index": index,
                    "type": "URL",
                    "label": button.get("text") or "",
                    # What the value is appended to, so the form can show it.
                    "url": button.get("url") or "",
                }
            )
        elif btype == "COPY_CODE":
            buttons.append(
                {
                    "index": index,
                    "type": "COPY_CODE",
                    "label": "Coupon code",
                    "default": button.get("example") or "",
                }
            )

    return {
        "parameter_format": "NAMED"
        if is_named(header_tokens or body_tokens)
        else "POSITIONAL",
        "header": {
            "format": header_format,
            "tokens": header_tokens,
            # Media headers always need an asset at send time, variables or not.
            "media": header_format in MEDIA_FORMATS,
            # So does a location header: a pin, the same for every recipient.
            "location": header_format == "LOCATION",
        },
        "body": {"tokens": body_tokens},
        "buttons": buttons,
        "contact_fields": list(CONTACT_FIELDS),
    }


def missing_variables(
    stored: dict | None, variables: dict | None, columns: list[str] | tuple = ()
) -> list[str]:
    """What the mapping does not cover. Checked once at create time, before a
    single message goes out — the alternative is discovering it ten thousand
    identical Graph rejections later. `columns` are the upload's own columns,
    which `contact.<column>` may also name."""
    required = required_variables(stored)
    variables = variables or {}
    missing: list[str] = []

    header = variables.get("header") or {}
    for token in required["header"]["tokens"]:
        if not str(header.get(token) or "").strip():
            missing.append(f"header {{{{{token}}}}}")
    if required["header"]["media"] and not str(header.get("media_id") or header.get("media") or "").strip():
        missing.append(f"{required['header']['format'].lower()} header asset")
    if required["header"]["location"]:
        for key in ("latitude", "longitude"):
            try:
                float(str(header.get(key)).strip())
            except ValueError:
                missing.append(f"location {key} (a number)")

    body = variables.get("body") or {}
    for token in required["body"]["tokens"]:
        if not str(body.get(token) or "").strip():
            missing.append(f"body {{{{{token}}}}}")

    buttons = variables.get("buttons") or {}
    for button in required["buttons"]:
        value = buttons.get(str(button["index"])) or button.get("default")
        if not str(value or "").strip():
            missing.append(f"button {button['index'] + 1} value")

    known = {*CONTACT_FIELDS, *columns}
    unknown = [
        spec
        for section in ("header", "body", "buttons")
        for spec in (variables.get(section) or {}).values()
        if isinstance(spec, str)
        and spec.startswith(_CONTACT_PREFIX)
        and spec[len(_CONTACT_PREFIX) :] not in known
    ]
    missing += [f"unknown contact field in {spec}" for spec in unknown]

    return missing


# --- the send-time payload --------------------------------------------------


def build_components(
    stored: dict | None, variables: dict | None, contact=None, fields: dict | None = None
) -> list[dict]:
    """The `components` array for one recipient.

    Only components that carry a value appear. A template whose body has no
    placeholders sends with no components at all, which is exactly what Meta
    expects — an empty parameters array is an error, not a no-op.
    """
    stored = stored or {}
    variables = variables or {}
    components: list[dict] = []

    header = stored.get("header") or {}
    header_format = header.get("format")
    header_vars = variables.get("header") or {}

    if header_format == "TEXT":
        tokens = variable_tokens(header.get("text") or "")
        if tokens:
            components.append(
                {
                    "type": "header",
                    "parameters": [
                        _text_param(
                            token,
                            _resolve(header_vars.get(token), contact, f"header {{{{{token}}}}}", fields),
                        )
                        for token in tokens
                    ],
                }
            )
    elif header_format in MEDIA_FORMATS:
        kind = MEDIA_FORMATS[header_format]
        media_id = str(header_vars.get("media_id") or "").strip()
        if media_id:
            media = {"id": media_id}
        else:
            link = _resolve(header_vars.get("media"), contact, f"{kind} header", fields)
            media = {"link": link}
        if kind == "document":
            # WhatsApp shows the URL's last segment otherwise, which for a
            # signed link is a wall of query string.
            media["filename"] = header_vars.get("filename") or (
                media["link"].rsplit("/", 1)[-1][:60] if "link" in media else "document.pdf"
            )
        components.append({"type": "header", "parameters": [{"type": kind, kind: media}]})
    elif header_format == "LOCATION":
        # Literal values only: one pin for the whole broadcast. Name and
        # address are optional to Meta and dropped when blank.
        location = {
            "latitude": str(header_vars.get("latitude")).strip(),
            "longitude": str(header_vars.get("longitude")).strip(),
        }
        for key in ("name", "address"):
            value = _clean(header_vars.get(key) or "")
            if value:
                location[key] = value
        components.append(
            {"type": "header", "parameters": [{"type": "location", "location": location}]}
        )

    body_tokens = variable_tokens((stored.get("body") or {}).get("text") or "")
    if body_tokens:
        body_vars = variables.get("body") or {}
        components.append(
            {
                "type": "body",
                "parameters": [
                    _text_param(
                        token,
                        _resolve(body_vars.get(token), contact, f"body {{{{{token}}}}}", fields),
                    )
                    for token in body_tokens
                ],
            }
        )

    button_vars = variables.get("buttons") or {}
    for index, button in enumerate(stored.get("buttons") or []):
        btype = button.get("type")
        key = str(index)

        if btype == "URL" and variable_tokens(button.get("url") or ""):
            # A URL button's variable is always the tail of the URL and always
            # a plain text parameter — it never takes parameter_name, whatever
            # format the rest of the template uses.
            value = _resolve(button_vars.get(key), contact, f"button {index + 1}", fields)
            components.append(
                {
                    "type": "button",
                    "sub_type": "url",
                    "index": key,
                    "parameters": [{"type": "text", "text": value}],
                }
            )
        elif btype == "COPY_CODE":
            value = _resolve(
                button_vars.get(key) or button.get("example"),
                contact,
                f"button {index + 1}",
                fields,
            )
            components.append(
                {
                    "type": "button",
                    "sub_type": "copy_code",
                    "index": key,
                    "parameters": [{"type": "coupon_code", "coupon_code": value}],
                }
            )

    return components

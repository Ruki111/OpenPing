import re

from modules.environment_variable_settings import settings

_HEADER_ALIASES = {
    "name": {"name"},
    "phone_country_code": {"phone_country_code", "country_code"},
    "phone_number": {"phone_number", "phone", "number"},
    "instagram_username": {"instagram_username", "instagram"},
    "facebook_user_id": {"facebook_user_id", "facebook"},
}
# The country code column is optional: numbers without one get
# settings.default_country_code.
_REQUIRED_FIELDS = {"name", "phone_number"}
# ponytail: national number length for the default country. 10 fits India
# (and the US and UK); a default country with other lengths needs a setting.
_NATIONAL_DIGITS = 10
_MAX_DIGITS = 15  # E.164


def normalize_phone(country_code: str | None, number: str | None) -> dict | None:
    """{country_code, number} in digits, or None if it isn't a usable number.

    - A number written with + or 00 carries its own code: kept as written, and
      any country code column is ignored.
    - A number with a country code column: the two joined, never rewritten
      (see payload.phone_digits for why).
    - Neither: the default code is added to a 10-digit number (a leading 0
      trunk prefix is dropped). Longer numbers are taken to include a code
      already and are kept as written.
    """
    raw = (number or "").strip()
    digits = re.sub(r"\D", "", raw)
    code = re.sub(r"\D", "", country_code or "")
    if raw.startswith("00"):
        digits = digits[2:]
    if raw.startswith(("+", "00")):
        code = ""
    elif not code:
        national = digits[1:] if len(digits) == _NATIONAL_DIGITS + 1 and digits.startswith("0") else digits
        if len(national) == _NATIONAL_DIGITS:
            code, digits = re.sub(r"\D", "", settings.default_country_code), national
        elif len(digits) < _NATIONAL_DIGITS:
            return None
    if not digits or len(code + digits) > _MAX_DIGITS:
        return None
    return {"country_code": code, "number": digits}

def _normalize_header(header: str) -> str:
    return header.strip().lower().replace(" ", "_")


def _map_headers(
    headers: list[str], mapping: dict[str, str] | None = None
) -> dict[str, int]:
    normalized = {
        _normalize_header(header): index for index, header in enumerate(headers)
    }
    field_indices: dict[str, int] = {}

    if mapping:
        for field, sheet_header in mapping.items():
            key = _normalize_header(sheet_header) if sheet_header else ""
            if field in _HEADER_ALIASES and key in normalized:
                field_indices[field] = normalized[key]
    else:
        for field, aliases in _HEADER_ALIASES.items():
            for alias in aliases:
                if alias in normalized:
                    field_indices[field] = normalized[alias]
                    break

    missing_fields = _REQUIRED_FIELDS - field_indices.keys()
    if missing_fields:
        missing = ", ".join(sorted(missing_fields))
        raise ValueError(f"Missing required columns: {missing}")

    return field_indices


def _row_to_contact_data(row: list[str], field_indices: dict[str, int]) -> dict | None:
    def get(field: str) -> str:
        index = field_indices.get(field)
        if index is None or index >= len(row):
            return ""
        return row[index]

    name = get("name")
    phone = normalize_phone(get("phone_country_code"), get("phone_number"))
    # Also how blank rows are skipped: they have no name or number either.
    if not name or phone is None:
        return None

    return {
        "name": name,
        "phone": phone,
        "instagram_username": get("instagram_username") or None,
        "facebook_user_id": get("facebook_user_id") or None,
    }


def read_rows(
    headers: list[str], rows: list[list[str]], mapping: dict[str, str] | None = None
) -> list[dict | None]:
    """Rows the browser read from a sheet, as contacts.

    One item per non-blank row, in order: the contact, with the row's own
    values as `fields`, or None if the row has no usable name or number.

    When ``mapping`` (our-field -> sheet-header) is given, columns are resolved
    from it instead of the built-in header aliases.
    """
    field_indices = _map_headers(headers, mapping)
    keys = set(_field_keys(headers, field_indices))
    names = [_normalize_header(header) for header in headers]
    contacts = []
    for row in rows:
        row = [cell.strip() for cell in row]
        if not any(row):
            continue
        contact = _row_to_contact_data(row, field_indices)
        if contact is not None:
            # Every column but the phone, by header, for template variables.
            contact["fields"] = {
                key: value for key, value in zip(names, row) if key in keys and value
            } | {"name": contact["name"]}
        contacts.append(contact)
    return contacts


def _field_keys(headers: list[str], field_indices: dict[str, int]) -> list[str]:
    """The keys of a row's fields: every column but the phone, plus "name"."""
    phone_columns = {
        field_indices[field]
        for field in ("phone_country_code", "phone_number")
        if field in field_indices
    }
    return [
        key
        for index, key in enumerate(_normalize_header(header) for header in headers)
        if key and index not in phone_columns
    ]


def check_headers(headers: list[str], mapping: dict[str, str] | None = None) -> list[str]:
    """The keys rows' fields will have. Raises ValueError now, before any row
    is sent, if the sheet can't be imported."""
    if not any(header.strip() for header in headers):
        raise ValueError("The file is empty")
    keys = _field_keys(headers, _map_headers(headers, mapping))
    return keys + ["name"] if "name" not in keys else keys

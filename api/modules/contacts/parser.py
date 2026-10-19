import csv
import io
import re
import zipfile
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

import xlrd
from openpyxl import load_workbook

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

SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
UNSUPPORTED_MESSAGE = "Only CSV and Excel files are allowed"

# What the three readers throw at a file that is not what its extension says.
# Translated to ValueError here, where the libraries are, so callers have one
# thing to catch: none of these are ValueError subclasses on their own.
_UNREADABLE = (
    csv.Error,
    zipfile.BadZipFile,
    xlrd.XLRDError,
    UnicodeDecodeError,
    KeyError,  # openpyxl, on a zip that is not a workbook
)


def _normalize_header(header: str) -> str:
    return header.strip().lower().replace(" ", "_")


def _cell_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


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


def _iter_csv_rows(file: BinaryIO) -> Iterator[list[str]]:
    # TextIOWrapper reads from the stream incrementally, and csv.reader yields
    # one full record at a time (handling quoted newlines correctly).
    text_file = io.TextIOWrapper(file, encoding="utf-8-sig", newline="")
    try:
        for row in csv.reader(text_file):
            yield [_cell_value(cell) for cell in row]
    finally:
        # Otherwise the wrapper closes the caller's file when it's collected,
        # and an upload can't be saved after its headers are checked. The
        # caller may have closed it already.
        with suppress(ValueError):
            text_file.detach()


def _iter_xlsx_rows(file: BinaryIO) -> Iterator[list[str]]:
    workbook = load_workbook(file, read_only=True, data_only=True)
    try:
        for row in workbook.active.iter_rows(values_only=True):
            yield [_cell_value(cell) for cell in row]
    finally:
        workbook.close()


def _iter_xls_rows(file: BinaryIO) -> Iterator[list[str]]:
    # xlrd has no streaming reader; the whole workbook is parsed up front.
    sheet = xlrd.open_workbook(file_contents=file.read()).sheet_by_index(0)
    for row_index in range(sheet.nrows):
        yield [
            _cell_value(sheet.cell_value(row_index, column))
            for column in range(sheet.ncols)
        ]


_READERS = {
    ".csv": _iter_csv_rows,
    ".xlsx": _iter_xlsx_rows,
    ".xls": _iter_xls_rows,
}


def _iter_raw_rows(file: BinaryIO, filename: str) -> Iterator[list[str]]:
    """Header row first, then data rows, whatever the format.

    One shape for all three readers is what lets the header mapping, the row
    mapping and the header preview each exist once — CSV and Excel used to run
    down separate pipelines that had to be kept identical by hand.
    """
    reader = _READERS.get(Path(filename).suffix.lower())
    if reader is None:
        raise ValueError(UNSUPPORTED_MESSAGE)

    try:
        yield from reader(file)
    except _UNREADABLE as error:
        raise ValueError(
            f"This file could not be read as {Path(filename).suffix.lower()[1:].upper()}. "
            "Check that its contents match its extension."
        ) from error


def iter_rows(
    file: BinaryIO, filename: str, mapping: dict[str, str] | None = None
) -> Iterator[dict | None]:
    """Stream a file's rows without loading them all into memory.

    One item per non-blank data row, in file order: the contact, with the
    row's own values as `fields`, or None if the row has no usable name or
    number. The order and count are stable, so an import can resume by
    skipping the rows it has done.

    When ``mapping`` (our-field -> sheet-header) is given, columns are resolved
    from it instead of the built-in header aliases.
    """
    rows = _iter_raw_rows(file, filename)
    headers = next(rows, None)
    if headers is None:
        return

    field_indices = _map_headers(headers, mapping)
    keys = set(_field_keys(headers, field_indices))
    names = [_normalize_header(header) for header in headers]
    for row in rows:
        if not any(row):
            continue
        contact = _row_to_contact_data(row, field_indices)
        if contact is not None:
            # Every column but the phone, by header, for template variables.
            contact["fields"] = {
                key: value for key, value in zip(names, row) if key in keys and value
            } | {"name": contact["name"]}
        yield contact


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


def check_headers(
    file: BinaryIO, filename: str, mapping: dict[str, str] | None = None
) -> list[str]:
    """The keys rows' fields will have. Raises ValueError now, at upload, if
    the file can't be imported."""
    headers = next(_iter_raw_rows(file, filename), None)
    if headers is None:
        raise ValueError("The file is empty")
    keys = _field_keys(headers, _map_headers(headers, mapping))
    return keys + ["name"] if "name" not in keys else keys


def parse_headers(file: BinaryIO, filename: str) -> list[str]:
    """The header row alone, for building a column mapping in the UI."""
    return next(_iter_raw_rows(file, filename), [])

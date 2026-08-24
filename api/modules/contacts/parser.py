import csv
import io
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

import xlrd
from openpyxl import load_workbook

_HEADER_ALIASES = {
    "name": {"name"},
    "phone_country_code": {"phone_country_code", "country_code"},
    "phone_number": {"phone_number", "phone", "number"},
    "instagram_username": {"instagram_username", "instagram"},
    "facebook_user_id": {"facebook_user_id", "facebook"},
}
_REQUIRED_FIELDS = {"name", "phone_country_code", "phone_number"}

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
    phone_country_code = get("phone_country_code")
    phone_number = get("phone_number")
    # Also how blank rows are skipped: they have no name or number either.
    if not name or not phone_country_code or not phone_number:
        return None

    return {
        "name": name,
        "phone": {
            "country_code": phone_country_code,
            "number": phone_number,
        },
        "instagram_username": get("instagram_username") or None,
        "facebook_user_id": get("facebook_user_id") or None,
    }


def _iter_csv_rows(file: BinaryIO) -> Iterator[list[str]]:
    # TextIOWrapper reads from the stream incrementally, and csv.reader yields
    # one full record at a time (handling quoted newlines correctly).
    text_file = io.TextIOWrapper(file, encoding="utf-8-sig", newline="")
    for row in csv.reader(text_file):
        yield [_cell_value(cell) for cell in row]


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


def iter_contact_rows(
    file: BinaryIO, filename: str, mapping: dict[str, str] | None = None
) -> Iterator[dict]:
    """Stream contact rows from a file without loading all rows into memory.

    When ``mapping`` (our-field -> sheet-header) is given, columns are resolved
    from it instead of the built-in header aliases.
    """
    rows = _iter_raw_rows(file, filename)
    headers = next(rows, None)
    if headers is None:
        return

    field_indices = _map_headers(headers, mapping)
    for row in rows:
        contact_data = _row_to_contact_data(row, field_indices)
        if contact_data is not None:
            yield contact_data


def parse_headers(file: BinaryIO, filename: str) -> list[str]:
    """The header row alone, for building a column mapping in the UI."""
    return next(_iter_raw_rows(file, filename), [])

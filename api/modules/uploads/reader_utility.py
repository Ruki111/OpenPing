"""Read an uploaded file's rows as the request body arrives. CSV is parsed a piece at a time; an
.xlsx is a zip, so it is held in memory (up to MAX_EXCEL) and read row by row. Nothing touches
disk. Cells are trimmed and blank rows skipped."""

import asyncio
import codecs
import csv
import io
from collections.abc import AsyncIterator, Iterator

MAX_CSV = 500 * 1024 * 1024
MAX_EXCEL = 20 * 1024 * 1024
# Rows read from an Excel sheet per hop to a thread: openpyxl is synchronous.
_EXCEL_STEP = 1000


class FileError(ValueError):
    """The file can't be imported; the message says why."""


def _kind(file_name: str) -> str:
    name = file_name.lower()
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".xlsx"):
        return "xlsx"
    if name.endswith(".xls"):
        raise FileError("Old .xls files aren't supported; save it as .xlsx or .csv")
    raise FileError("Only CSV and Excel (.xlsx) files are allowed")


def _record_end(text: str) -> int:
    """Where the last complete CSV record ends: after the last newline outside quotes, 0 if none.
    Splitting on quotes alternates outside/inside, so only even parts are outside."""
    parts = text.split('"')
    for k in range(len(parts) - 1 - (len(parts) - 1) % 2, -1, -2):
        if (newline := parts[k].rfind("\n")) >= 0:
            return sum(len(p) + 1 for p in parts[:k]) + newline + 1
    return 0


async def _csv(chunks: AsyncIterator[bytes]) -> AsyncIterator[list[str]]:
    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="replace")
    pending, size = "", 0
    async for chunk in chunks:
        size += len(chunk)
        if size > MAX_CSV:
            raise FileError(f"CSV files can be at most {MAX_CSV // 1024 // 1024} MB")
        pending += decoder.decode(chunk)
        if end := _record_end(pending):
            for row in csv.reader(io.StringIO(pending[:end])):
                yield row
            pending = pending[end:]
    pending += decoder.decode(b"", final=True)
    for row in csv.reader(io.StringIO(pending)):
        yield row


def _cell(value) -> str:
    # Phone numbers stored as numbers: 919876543210, not 919876543210.0 or 9.19e11.
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "" if value is None else str(value)


def _sheet(data: bytes) -> Iterator[list[str]]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:
        raise FileError("This file could not be read as an Excel (.xlsx) workbook") from error
    for row in workbook.worksheets[0].iter_rows(values_only=True):
        yield [_cell(value) for value in row]


async def _excel(chunks: AsyncIterator[bytes]) -> AsyncIterator[list[str]]:
    data = bytearray()
    async for chunk in chunks:
        data += chunk
        if len(data) > MAX_EXCEL:
            raise FileError(f"Excel files can be at most {MAX_EXCEL // 1024 // 1024} MB; save bigger ones as CSV")
    rows = _sheet(bytes(data))
    del data
    while step := await asyncio.to_thread(lambda: [row for _, row in zip(range(_EXCEL_STEP), rows)]):
        for row in step:
            yield row


async def rows(chunks: AsyncIterator[bytes], file_name: str) -> AsyncIterator[list[str]]:
    """The file's non-blank rows, header first, trimmed."""
    read = _csv if _kind(file_name) == "csv" else _excel
    async for row in read(chunks):
        row = [cell.strip() for cell in row]
        if any(row):
            yield row


if __name__ == "__main__":
    async def demo(data: bytes, name="x.csv", size=7) -> list[list[str]]:
        async def chunks():
            for i in range(0, len(data), size):
                yield data[i:i + size]
        return [row async for row in rows(chunks(), name)]

    text = '﻿Name,Phone\n"Ada, ""A""",91 98\r\n\n"two\nlines",12\n,\nlast,1'.encode()
    expected = [["Name", "Phone"], ['Ada, "A"', "91 98"], ["two\nlines", "12"], ["last", "1"]]
    for size in (1, 3, 7, 1000):
        assert asyncio.run(demo(text, size=size)) == expected, size
    assert _record_end('a,"b\nc') == 0 and _record_end('a\n"b\nc') == 2
    try:
        asyncio.run(demo(b"x", "people.xls"))
        raise AssertionError("xls accepted")
    except FileError:
        pass
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["Name", "Phone"])
    book.active.append(["Ada", 919876543210])
    book.active.append([None, None])
    book.active.append(["Bob", 9.1e11])
    saved = io.BytesIO()
    book.save(saved)
    assert asyncio.run(demo(saved.getvalue(), "x.xlsx", 4096)) == [
        ["Name", "Phone"], ["Ada", "919876543210"], ["Bob", "910000000000"]]
    print("reader: all checks passed")

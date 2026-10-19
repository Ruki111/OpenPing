"""Checks for the contact file parser.

CSV, XLSX and XLS used to run down separate pipelines that had to be kept
identical by hand; they now share one. These assert they still agree, and that
a file which is not what its extension claims fails as a 400-shaped ValueError
rather than a library exception nobody catches.

    PYTHONPATH=. .venv/bin/python test_contacts_parser.py
"""

import io
import sys

from openpyxl import Workbook

from modules.contacts.parser import iter_rows, parse_headers


def iter_contact_rows(file, filename, mapping=None):
    """The usable contacts, without the per-file fields (checked separately)."""
    return [
        {k: v for k, v in row.items() if k != "fields"}
        for row in iter_rows(file, filename, mapping)
        if row
    ]

ROWS = [
    ["Name", "Country Code", "Phone Number", "Instagram", "Facebook"],
    ["Ada", "+44", "7700900001", "ada", "fb-1"],
    ["Grace", "+1", "5550100", "", ""],
    ["", "", "", "", ""],  # blank row, skipped
    ["NoPhone", "+1", "", "", ""],  # incomplete, skipped
]

EXPECTED = [
    {
        "name": "Ada",
        "phone": {"country_code": "44", "number": "7700900001"},
        "instagram_username": "ada",
        "facebook_user_id": "fb-1",
    },
    {
        "name": "Grace",
        "phone": {"country_code": "1", "number": "5550100"},
        "instagram_username": None,
        "facebook_user_id": None,
    },
]


def as_csv(rows) -> io.BytesIO:
    text = "\n".join(",".join(cell for cell in row) for row in rows)
    return io.BytesIO(text.encode("utf-8"))


def as_xlsx(rows) -> io.BytesIO:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer


def check(failures, label, actual, expected):
    if actual != expected:
        failures.append(f"{label}: got {actual!r}, wanted {expected!r}")


def rejects(failures, label, call, expected_fragment):
    try:
        call()
    except ValueError as error:
        if expected_fragment.lower() not in str(error).lower():
            failures.append(f"{label}: wrong message {str(error)!r}")
        return
    failures.append(f"{label}: accepted, should have raised ValueError")


def main() -> int:
    failures: list[str] = []

    # Both formats, same rows, same output.
    for label, build, filename in (
        ("csv", as_csv, "contacts.csv"),
        ("xlsx", as_xlsx, "contacts.xlsx"),
    ):
        check(
            failures,
            f"{label} header aliases",
            list(iter_contact_rows(build(ROWS), filename)),
            EXPECTED,
        )
        check(
            failures,
            f"{label} header preview",
            parse_headers(build(ROWS), filename),
            ROWS[0],
        )

    # One item per non-blank row, unusable ones as None, so an import can
    # resume by count. Fields are the row's other columns, by header.
    rows = list(iter_rows(as_csv(ROWS), "contacts.csv"))
    check(failures, "unusable rows kept in place as None", [r and r["name"] for r in rows], ["Ada", "Grace", None])
    check(failures, "fields: every column but the phone",
          rows[0]["fields"], {"name": "Ada", "instagram": "ada", "facebook": "fb-1"})

    # An explicit mapping overrides the aliases, including odd column names.
    odd = [["Full name", "cc", "msisdn"], ["Ada", "+44", "7700900001"]]
    check(
        failures,
        "explicit mapping",
        list(
            iter_contact_rows(
                as_csv(odd),
                "contacts.csv",
                {
                    "name": "Full name",
                    "phone_country_code": "cc",
                    "phone_number": "msisdn",
                },
            )
        ),
        [
            {
                "name": "Ada",
                "phone": {"country_code": "44", "number": "7700900001"},
                "instagram_username": None,
                "facebook_user_id": None,
            }
        ],
    )

    # A mapping that names columns the sheet does not have is still missing them.
    rejects(
        failures,
        "mapping pointing at absent columns",
        lambda: list(
            iter_contact_rows(as_csv(odd), "contacts.csv", {"name": "Nope"})
        ),
        "missing required columns",
    )
    rejects(
        failures,
        "sheet without the required columns",
        lambda: list(iter_contact_rows(as_csv([["a", "b"], ["1", "2"]]), "x.csv")),
        "missing required columns",
    )

    # Wrong contents for the extension: a library exception must not escape.
    rejects(
        failures,
        "csv bytes named .xlsx",
        lambda: list(iter_contact_rows(as_csv(ROWS), "contacts.xlsx")),
        "could not be read",
    )
    rejects(
        failures,
        "csv bytes named .xls",
        lambda: list(iter_contact_rows(as_csv(ROWS), "contacts.xls")),
        "could not be read",
    )
    rejects(
        failures,
        "xlsx bytes named .csv",
        lambda: list(iter_contact_rows(as_xlsx(ROWS), "contacts.csv")),
        "could not be read",
    )
    rejects(
        failures,
        "unsupported extension",
        lambda: list(iter_contact_rows(as_csv(ROWS), "contacts.txt")),
        "only csv and excel",
    )

    # An empty file is empty, not an error.
    check(failures, "empty csv rows", list(iter_contact_rows(io.BytesIO(b""), "x.csv")), [])
    check(failures, "empty csv headers", parse_headers(io.BytesIO(b""), "x.csv"), [])

    for line in failures:
        print("FAIL", line)
    print(f"contacts parser: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

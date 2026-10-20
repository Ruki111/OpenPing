"""Checks for the contact row parser.

The browser reads the CSV or Excel file and sends its header row and rows as
strings; these check how the server turns them into contacts.

    PYTHONPATH=. .venv/bin/python test_contacts_parser.py
"""

import sys

from modules.contacts.parser import check_headers, read_rows

ROWS = [
    ["Name", "Country Code", "Phone Number", "Instagram", "Facebook"],
    [" Ada ", "+44", "7700900001", "ada", "fb-1"],
    ["Grace", "+1", "5550100", "", ""],
    ["", "", " ", "", ""],  # blank row, skipped
    ["NoPhone", "+1", "", "", ""],  # incomplete: None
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


def contacts(headers, rows, mapping=None):
    """The usable contacts, without the per-file fields (checked separately)."""
    return [
        {k: v for k, v in row.items() if k != "fields"}
        for row in read_rows(headers, rows, mapping)
        if row
    ]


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
    headers, rows = ROWS[0], ROWS[1:]

    check(failures, "header aliases, cells trimmed", contacts(headers, rows), EXPECTED)

    # One item per non-blank row, unusable ones as None. Fields are the row's
    # other columns, by header.
    parsed = read_rows(headers, rows)
    check(failures, "unusable rows kept in place as None", [r and r["name"] for r in parsed], ["Ada", "Grace", None])
    check(failures, "fields: every column but the phone",
          parsed[0]["fields"], {"name": "Ada", "instagram": "ada", "facebook": "fb-1"})
    check(failures, "columns a template can use", check_headers(headers),
          ["name", "instagram", "facebook"])

    # An explicit mapping overrides the aliases, including odd column names.
    odd = ["Full name", "cc", "msisdn"]
    mapping = {"name": "Full name", "phone_country_code": "cc", "phone_number": "msisdn"}
    check(
        failures,
        "explicit mapping",
        contacts(odd, [["Ada", "+44", "7700900001"]], mapping),
        [{"name": "Ada", "phone": {"country_code": "44", "number": "7700900001"},
          "instagram_username": None, "facebook_user_id": None}],
    )
    check(failures, "mapping: name column is a field", check_headers(odd, mapping), ["full_name", "name"])

    # Refused before any row is sent.
    rejects(failures, "mapping pointing at absent columns",
            lambda: check_headers(odd, {"name": "Nope"}), "missing required columns")
    rejects(failures, "sheet without the required columns",
            lambda: check_headers(["a", "b"]), "missing required columns")
    rejects(failures, "empty file", lambda: check_headers([]), "empty")
    rejects(failures, "blank header row", lambda: check_headers(["", " "]), "empty")

    # A short row (trailing empty cells dropped by the reader) is fine.
    check(failures, "short row", contacts(headers, [["Ada", "+44", "7700900001"]])[0]["facebook_user_id"], None)

    for line in failures:
        print("FAIL", line)
    print(f"contacts parser: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

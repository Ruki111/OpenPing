"""Uploads: the browser sends a file's rows in batches; no file reaches us.

Checks the summary counts, that existing contacts are left alone while the
file's own values are kept per upload, that a batch sent again (a retry) or
two requests at once count nothing twice, that a gap is refused, and that an
upload its browser stopped sending to fails.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_uploads.py
"""

import asyncio

import httpx
from sqlalchemy import text

from modules.environment_variable_settings import settings
from modules.uploads import audience
from test_broadcasts_api import PASSWORD, RUN, USER, cleanup, drop_audiences, seed, send_sheet, skip_rabbitmq

ADA = "919876543210"  # seeded by test_broadcasts_api.seed()
_BASE = int(RUN, 16) % 900_000 + 100_000  # numbers unique to this run


def new(i: int) -> str:
    return f"{7_000_000_000 + _BASE * 10 + i}"  # 10 digits, gets 91


def sheet(n: int, start: int = 0) -> list[list[str]]:
    """n new numbers, plus Ada under another name, a repeat, a bad row and a blank one."""
    rows = [["Full Name", "Mobile", "Coupon"]]
    rows += [[f"Person {i}", new(i), f"C{i}"] for i in range(start, start + n)]
    rows += [["Ada From File", f"+{ADA}", "ADA20"], ["Person Again", new(start), "AGAIN"], ["No Number", "12", "X"], ["", "", ""]]
    return rows


MAPPING = {"name": "Full Name", "phone_number": "Mobile"}


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    import main
    skip_rabbitmq()
    from modules.db import engine, init_db
    from modules.uploads import importer

    failures = []

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def sql(statement: str, **params):
        async with engine.begin() as conn:
            return await conn.execute(text(statement), params)

    await init_db()
    owner_id, _, (ada_id, _) = await seed()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
            assert (await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})).status_code == 200

            async def summary(upload_id: int) -> dict:
                return (await client.get(f"/uploads/{upload_id}")).json()["upload"]

            async def finish(upload_id: int) -> dict:
                return (await client.post(f"/uploads/{upload_id}/finish")).json()["upload"]

            def rows(upload_id: int, start: int, batch: list[list[str]]):
                return client.post(f"/uploads/{upload_id}/rows", json={"start": start, "rows": batch})

            def counts(u: dict) -> tuple:
                return u["status"], u["rows_done"], u["invalid_rows"], u["new_contacts"], u["contacts"]

            # 1. Refused at once if the file can't be imported.
            before = (await sql("SELECT count(*) FROM uploads")).scalar_one()
            response = await client.post("/uploads", json={"file_name": "x.csv", "headers": ["Full Name", "Coupon"]})
            check("missing phone column: 400 straight away", response.status_code == 400, response.text)
            check("and no upload is created", (await sql("SELECT count(*) FROM uploads")).scalar_one() == before)

            # 2. Sent in batches of 2, then finished. 3 new + Ada + a repeat +
            # a bad row; the blank row is sent but isn't invalid.
            created = await send_sheet(client, "people.csv", sheet(3), MAPPING, batch=2)
            check("still IMPORTING until finished", created["status"] == "IMPORTING", created)
            done = await finish(created["id"])
            check("summary: DONE, 7 rows, 1 invalid, 3 new contacts, 4 contacts",
                  counts(done) == ("DONE", 7, 1, 3, 4), counts(done))
            ada = (await sql("SELECT name FROM contacts WHERE id = :i", i=ada_id)).scalar_one()
            check("an existing contact is unchanged", ada == "Ada Lovelace", ada)
            members = await audience.page(created["id"], limit=100)
            phones = dict((await sql("SELECT id, phone_digits FROM contacts WHERE id = ANY(:i)", i=members)).all())
            fields = {phones[i]: f for i, f in (await audience.fields(created["id"], members)).items()}
            check("the file's own values are kept for this upload",
                  fields.get(ADA) == {"name": "Ada From File", "full_name": "Ada From File", "coupon": "ADA20"}, fields.get(ADA))
            check("a number twice in the file keeps its first row",
                  fields.get("91" + new(0), {}).get("coupon") == "C0", fields.get("91" + new(0)))
            response = await rows(created["id"], 7, [["Late", new(9), "X"]])
            check("a finished upload takes no more rows", response.status_code == 409, response.text)
            check("finishing again changes nothing", counts(await finish(created["id"])) == counts(done))

            # 3. A batch sent again, whole or overlapping, counts once.
            data = sheet(5, start=100)
            retried = await send_sheet(client, "retry.csv", data[:3], MAPPING)  # header + 2 rows
            response = await rows(retried["id"], 0, data[1:3])
            check("the same batch again: 200, nothing added",
                  response.status_code == 200 and counts(response.json()["upload"]) == counts(retried),
                  (response.status_code, response.text[:200]))
            response = await rows(retried["id"], 1, data[2:5])  # rows 1-3; row 1 was done
            check("an overlapping batch: only the new rows are added",
                  response.json()["upload"]["rows_done"] == 4, response.text[:200])
            response = await rows(retried["id"], 9, data[9:])
            check("a gap is refused with where to send from",
                  response.status_code == 409 and "send from row 4" in response.text, response.text)
            for start in range(4, len(data) - 1):
                await rows(retried["id"], start, [data[start + 1]])
            check("then the same totals as sending it once",
                  counts(await finish(retried["id"])) == ("DONE", 9, 1, 5, 6), counts(await summary(retried["id"])))

            # 4. Two requests with one batch at once: nothing counted twice.
            data = sheet(9, start=200)
            both = (await client.post("/uploads", json={"file_name": "both.csv", "headers": data[0], "mapping": MAPPING})).json()["upload"]
            await asyncio.gather(rows(both["id"], 0, data[1:]), rows(both["id"], 0, data[1:]))
            raced = await finish(both["id"])
            linked = await audience.count_after(both["id"], 0)
            check("two requests at once: counts match one",
                  counts(raced) == ("DONE", 13, 1, 9, 10) and linked == 10, (counts(raced), linked))

            response = await rows(both["id"], 0, [["x", "y", "z"]] * (importer.CHUNK + 1))
            check("a batch over 5,000 rows is refused", response.status_code == 422, response.status_code)

            # 5. Nothing valid: FAILED with a reason, and its list dropped.
            empty = await send_sheet(client, "empty.csv", [["Full Name", "Mobile"], ["Nobody", "12"]], MAPPING)
            failed = await finish(empty["id"])
            check("no valid rows: FAILED with a reason",
                  failed["status"] == "FAILED" and "No valid contacts" in (failed["error"] or ""), failed)

            # 6. The browser stopped sending (tab closed): FAILED after an hour.
            left = await send_sheet(client, "left.csv", sheet(1, start=300)[:2], MAPPING)
            await importer.fail_abandoned()
            check("an upload still being sent is left alone", (await summary(left["id"]))["status"] == "IMPORTING")
            await sql("UPDATE uploads SET updated_at = now() - interval '2 hours' WHERE id = :u", u=left["id"])
            check("an abandoned one fails", await importer.fail_abandoned() >= 1)
            gone = await summary(left["id"])
            check("with a reason, and its list is dropped",
                  gone["status"] == "FAILED" and "upload it again" in gone["error"] and not await audience.exists(left["id"]),
                  gone)

            listed = (await client.get("/uploads")).json()["uploads"]
            check("GET /uploads lists them newest first", listed[0]["id"] == left["id"])
    finally:
        await drop_audiences(owner_id)
        await sql("DELETE FROM uploads WHERE uploaded_by = :o", o=owner_id)
        await cleanup(owner_id)

    print(f"uploads: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

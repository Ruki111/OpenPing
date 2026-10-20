"""Check file uploads read by the API, queued row imports, counts, idempotency, retries, and
abandonment. Requires RabbitMQ/Redis and DATABASE_URL naming an openping_tests database."""

import asyncio
import io
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.environment_variable_settings import settings
from modules.uploads import audience, reader
from tests.broadcasts.test_broadcasts_api import (
    PASSWORD, RUN, USER, cleanup, csv_bytes, drop_audiences, post_file, seed, send_sheet, skip_rabbitmq,
)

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
    from modules.uploads import importer

    real_publish = importer.publish
    skip_rabbitmq()
    from modules.db import engine, init_db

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
                return (await client.get(f"/contacts/uploads/{upload_id}")).json()["upload"]

            async def age(upload_id: int):
                """As if the upload started, and last moved, two hours ago."""
                await sql("UPDATE uploads SET created_at = now() - interval '2 hours', "
                          "updated_at = now() - interval '2 hours' WHERE id = :u", u=upload_id)

            def counts(u: dict) -> tuple:
                return u["status"], u["rows_done"], u["invalid_rows"], u["new_contacts"], u["contacts"]

            def held_publish():
                """Queue into a list, as RabbitMQ would hold batches with no worker running."""
                held = []
                return held, patch.object(importer, "publish", AsyncMock(side_effect=held.append))

            # 1. Refused at once if the file can't be imported.
            before = (await sql("SELECT count(*) FROM uploads")).scalar_one()
            response = await post_file(client, "x.csv", csv_bytes([["Full Name", "Coupon"], ["Ada", "A"]]))
            check("missing phone column: 400 straight away", response.status_code == 400, response.text)
            response = await post_file(client, "x.xls", b"anything")
            check("an old .xls file: 400 with what to do",
                  response.status_code == 400 and ".xlsx" in response.text, response.text)
            response = await post_file(client, "x.csv", b"")
            check("an empty file: 400", response.status_code == 400 and "empty" in response.text, response.text)
            check("and no upload is created", (await sql("SELECT count(*) FROM uploads")).scalar_one() == before)

            # 2. The header row alone, for mapping columns.
            response = await client.post("/contacts/uploads/headers", params={"file_name": "people.csv"},
                                         content=csv_bytes(sheet(3)))
            check("POST /contacts/uploads/headers returns the header row",
                  response.json() == {"headers": ["Full Name", "Mobile", "Coupon"]}, response.text)

            # 3. 3 new + Ada + a repeat + a bad row; the blank row is skipped.
            with patch.object(importer, "CHUNK", 2):
                done = await send_sheet(client, "people.csv", sheet(3), MAPPING)
            check("summary: DONE, 6 rows, 1 invalid, 3 new contacts, 4 contacts",
                  counts(done) == ("DONE", 6, 1, 3, 4), counts(done))
            ada = (await sql("SELECT name FROM contacts WHERE id = :i", i=ada_id)).scalar_one()
            check("an existing contact is unchanged", ada == "Ada Lovelace", ada)
            members = await audience.page(done["id"], limit=100)
            phones = dict((await sql("SELECT id, phone_digits FROM contacts WHERE id = ANY(:i)", i=members)).all())
            fields = {phones[i]: f for i, f in (await audience.fields(done["id"], members)).items()}
            check("the file's own values are kept for this upload",
                  fields.get(ADA) == {"name": "Ada From File", "full_name": "Ada From File", "coupon": "ADA20"}, fields.get(ADA))
            check("a number twice in the file keeps its first row",
                  fields.get("91" + new(0), {}).get("coupon") == "C0", fields.get("91" + new(0)))

            # 4. An Excel file, numbers stored as numbers.
            from openpyxl import Workbook

            book = Workbook()
            for row in [["Full Name", "Mobile"], ["Excel One", int(new(700))], ["Excel Two", float(new(701))]]:
                book.active.append(row)
            saved = io.BytesIO()
            book.save(saved)
            response = await post_file(client, "people.xlsx", saved.getvalue(), MAPPING)
            excel = response.json()["upload"]
            check("an .xlsx file: DONE, 2 new contacts", counts(excel) == ("DONE", 2, 0, 2, 2), counts(excel))

            # 5. The worker saves batches in any order, and a batch delivered twice counts once.
            held, holding = held_publish()
            with patch.object(importer, "CHUNK", 2), holding:
                mixed = await send_sheet(client, "mixed.csv", sheet(5, start=100), MAPPING)
            check("every row queued, none saved yet: IMPORTING", mixed["status"] == "IMPORTING" and len(held) == 4,
                  (mixed["status"], len(held)))
            for number in (2, 1, 0, 1):
                await importer.handle(held[number])
            halfway = await summary(mixed["id"])
            check("batches out of order and one twice: counted once, still IMPORTING",
                  counts(halfway) == ("IMPORTING", 6, 0, 5, 6), counts(halfway))
            await asyncio.gather(importer.handle(held[3]), importer.handle(held[3]))
            check("the last batch, saved twice at once: DONE with one import's totals",
                  counts(await summary(mixed["id"])) == ("DONE", 8, 1, 5, 6), counts(await summary(mixed["id"])))

            # 6. RabbitMQ refuses a batch partway: 503, and the upload fails rather than stay half-done.
            with patch.object(importer, "CHUNK", 2), \
                    patch.object(importer, "publish", AsyncMock(side_effect=[None, ConnectionError("broker down")])):
                response = await post_file(client, "queue-down.csv", csv_bytes(sheet(3, start=200)), MAPPING)
            latest = (await client.get("/contacts/uploads")).json()["uploads"][0]
            check("queue down: 503 to retry, and the upload FAILED",
                  response.status_code == 503 and latest["file_name"] == "queue-down.csv"
                  and latest["status"] == "FAILED", (response.status_code, latest["status"]))

            # 7. A file that turns out unreadable partway: 400, the upload FAILED and its list dropped.
            async def pieces(data: bytes):
                for i in range(0, len(data), 20):
                    yield data[i:i + 20]

            with patch.object(importer, "CHUNK", 2), patch.object(reader, "MAX_CSV", 60):
                response = await post_file(client, "big.csv", pieces(csv_bytes(sheet(5, start=250))), MAPPING)
            latest = (await client.get("/contacts/uploads")).json()["uploads"][0]
            check("too big, found partway: 400, FAILED, nothing kept",
                  response.status_code == 400 and "at most" in response.text and latest["status"] == "FAILED"
                  and not await audience.exists(latest["id"]), (response.status_code, latest["status"]))

            # 8. Nothing valid: FAILED with a reason, and its list dropped.
            failed = await send_sheet(client, "empty.csv", [["Full Name", "Mobile"], ["Nobody", "12"]], MAPPING)
            check("no valid rows: FAILED with a reason",
                  failed["status"] == "FAILED" and "No valid contacts" in (failed["error"] or ""), failed)

            # 9. The request died mid-file (an API restart): FAILED after an hour.
            async def started() -> int:
                return (await sql("INSERT INTO uploads (file_name, uploaded_by, status, rows_done, invalid_rows, new_contacts, "
                                  "contacts, created_at, updated_at) VALUES ('left.csv', :o, 'IMPORTING', 0, 0, 0, 0, "
                                  "now(), now()) RETURNING id", o=owner_id)).scalar_one()

            left = await started()
            await importer.fail_abandoned()
            check("an upload still being read is left alone", (await summary(left))["status"] == "IMPORTING")
            await age(left)
            check("an abandoned one fails", await importer.fail_abandoned() >= 1)
            gone = await summary(left)
            check("with a reason, and its list is dropped",
                  gone["status"] == "FAILED" and "upload it again" in gone["error"] and not await audience.exists(left),
                  gone)

            # 10. The worker down for two hours: batches wait, nothing is failed or lost.
            held, holding = held_publish()
            with patch.object(importer, "CHUNK", 2), holding:
                sent = await send_sheet(client, "outage.csv", sheet(3, start=500), MAPPING)
            await age(sent["id"])
            await importer.fail_abandoned()
            check("worker down 2h: a fully queued upload is not failed",
                  (await summary(sent["id"]))["status"] == "IMPORTING" and len(held) == 3, len(held))
            for job in held:
                await importer.handle(job)
            check("the worker back: every held batch saved, DONE",
                  counts(await summary(sent["id"])) == ("DONE", 6, 1, 3, 4), counts(await summary(sent["id"])))

            # 11. The real queue and worker; the first try at a batch fails.
            importer.publish = real_publish
            real_import = importer.import_batch
            tries = 0

            async def flaky(*args):
                nonlocal tries
                tries += 1
                if tries == 1:
                    raise ConnectionError("database down")
                return await real_import(*args)

            with patch.object(importer, "QUEUE", f"import-test-{RUN}"), patch.object(importer, "RETRY_SECONDS", 0.1), \
                    patch.object(importer, "import_batch", flaky):
                # Queue while the worker is down; startup cleanup must preserve fully submitted
                # uploads even after two hours.
                with patch.object(importer, "CHUNK", 3):
                    queued = await send_sheet(client, "queued.csv", sheet(2, start=400), MAPPING)
                await age(queued["id"])
                worker = asyncio.create_task(importer.run_forever())
                try:
                    for _ in range(100):
                        if (queued := await summary(queued["id"]))["status"] != "IMPORTING":
                            break
                        await asyncio.sleep(0.1)
                    check("RabbitMQ kept the batches through a 2h outage; a failed one retried: DONE",
                          counts(queued) == ("DONE", 5, 1, 2, 3) and tries == 3, (counts(queued), tries))
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)
                    channel = await importer.get_channel()
                    await channel.queue_delete(importer.QUEUE)
                    from modules.broadcasts import queue as broadcast_queue

                    await broadcast_queue.close()

            listed = (await client.get("/contacts/uploads")).json()["uploads"]
            check("GET /contacts/uploads lists them newest first", listed[0]["id"] == queued["id"])
    finally:
        await drop_audiences(owner_id)
        await sql("DELETE FROM uploads WHERE uploaded_by = :o", o=owner_id)
        await cleanup(owner_id)

    print(f"uploads: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

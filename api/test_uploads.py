"""Uploads: the browser sends a file's rows in numbered batches, the API
queues them, and the import worker saves them; no file reaches us.

Checks the summary counts, that existing contacts are left alone while the
file's own values are kept per upload, that batches out of order, sent twice
or saved side by side count once, that the upload is only DONE once every row
is saved, that a batch the worker fails on is retried from the queue, the real
RabbitMQ round trip, and that an upload its browser stopped sending to fails.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_uploads.py
"""

import asyncio
from unittest.mock import AsyncMock, patch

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
                return (await client.get(f"/uploads/{upload_id}")).json()["upload"]

            async def age(upload_id: int):
                """As if the upload started, and last moved, two hours ago."""
                await sql("UPDATE uploads SET created_at = now() - interval '2 hours', "
                          "updated_at = now() - interval '2 hours' WHERE id = :u", u=upload_id)

            def batch(upload_id: int, number: int, rows: list[list[str]]):
                return client.post(f"/uploads/{upload_id}/rows", json={"batch": number, "rows": rows})

            def counts(u: dict) -> tuple:
                return u["status"], u["rows_done"], u["invalid_rows"], u["new_contacts"], u["contacts"]

            # 1. Refused at once if the file can't be imported.
            before = (await sql("SELECT count(*) FROM uploads")).scalar_one()
            response = await client.post("/uploads", json={"file_name": "x.csv", "headers": ["Full Name", "Coupon"]})
            check("missing phone column: 400 straight away", response.status_code == 400, response.text)
            check("and no upload is created", (await sql("SELECT count(*) FROM uploads")).scalar_one() == before)

            # 2. Batches of 2, saved as they come. 3 new + Ada + a repeat +
            # a bad row; the blank row is a row but isn't invalid.
            done = await send_sheet(client, "people.csv", sheet(3), MAPPING, batch=2)
            check("summary: DONE, 7 rows, 1 invalid, 3 new contacts, 4 contacts",
                  counts(done) == ("DONE", 7, 1, 3, 4), counts(done))
            ada = (await sql("SELECT name FROM contacts WHERE id = :i", i=ada_id)).scalar_one()
            check("an existing contact is unchanged", ada == "Ada Lovelace", ada)
            members = await audience.page(done["id"], limit=100)
            phones = dict((await sql("SELECT id, phone_digits FROM contacts WHERE id = ANY(:i)", i=members)).all())
            fields = {phones[i]: f for i, f in (await audience.fields(done["id"], members)).items()}
            check("the file's own values are kept for this upload",
                  fields.get(ADA) == {"name": "Ada From File", "full_name": "Ada From File", "coupon": "ADA20"}, fields.get(ADA))
            check("a number twice in the file keeps its first row",
                  fields.get("91" + new(0), {}).get("coupon") == "C0", fields.get("91" + new(0)))
            response = await batch(done["id"], 9, [["Late", new(9), "X"]])
            check("a finished upload takes no more rows", response.status_code == 409, response.text)

            # 3. Not DONE until every row the browser sent is saved, whatever
            # the order; a batch sent twice counts once.
            data = sheet(5, start=100)  # 9 rows: batches 0-3 of 2, batch 4 of 1
            mixed = await send_sheet(client, "mixed.csv", [data[0]], MAPPING, finish=False)
            await client.post(f"/uploads/{mixed['id']}/finish", json={"rows_total": 9})
            check("the total alone isn't DONE", (await summary(mixed["id"]))["status"] == "IMPORTING")
            for number in (4, 2, 0, 2, 1):
                await batch(mixed["id"], number, data[1 + number * 2: 3 + number * 2])
            halfway = await summary(mixed["id"])
            check("batches out of order and one twice: counted once, still IMPORTING",
                  counts(halfway) == ("IMPORTING", 7, 0, 5, 6), counts(halfway))
            await asyncio.gather(batch(mixed["id"], 3, data[7:9]), batch(mixed["id"], 3, data[7:9]))
            check("the last batch, saved twice at once: DONE with one import's totals",
                  counts(await summary(mixed["id"])) == ("DONE", 9, 1, 5, 6), counts(await summary(mixed["id"])))

            response = await batch(mixed["id"], 0, [["x", "y", "z"]] * (importer.CHUNK + 1))
            check("a batch over 5,000 rows is refused", response.status_code == 422, response.status_code)

            # 4. RabbitMQ refuses the batch: 503, so the browser sends it again.
            open_upload = await send_sheet(client, "queue-down.csv", [data[0]], MAPPING, finish=False)
            with patch.object(importer, "publish", AsyncMock(side_effect=ConnectionError("broker down"))):
                response = await batch(open_upload["id"], 0, data[1:3])
            check("queue down: 503 to retry", response.status_code == 503, response.text)

            # 5. Nothing valid: FAILED with a reason, and its list dropped.
            failed = await send_sheet(client, "empty.csv", [["Full Name", "Mobile"], ["Nobody", "12"]], MAPPING)
            check("no valid rows: FAILED with a reason",
                  failed["status"] == "FAILED" and "No valid contacts" in (failed["error"] or ""), failed)

            # 6. The browser stopped sending (tab closed): FAILED after an hour.
            left = await send_sheet(client, "left.csv", sheet(1, start=300)[:2], MAPPING, finish=False)
            await importer.fail_abandoned()
            check("an upload still being sent is left alone", (await summary(left["id"]))["status"] == "IMPORTING")
            await age(left["id"])
            check("an abandoned one fails", await importer.fail_abandoned() >= 1)
            gone = await summary(left["id"])
            check("with a reason, and its list is dropped",
                  gone["status"] == "FAILED" and "upload it again" in gone["error"] and not await audience.exists(left["id"]),
                  gone)

            # 7. The worker down for two hours: batches wait, nothing is
            # failed or lost. Held here as the queue would hold them.
            held = []
            with patch.object(importer, "publish", AsyncMock(side_effect=held.append)):
                sent = await send_sheet(client, "outage.csv", sheet(3, start=500), MAPPING, batch=2)
                partial = await send_sheet(client, "outage-left.csv", sheet(3, start=600), MAPPING, batch=2,
                                           finish=False)
            await age(sent["id"]), await age(partial["id"])
            await importer.fail_abandoned()
            check("worker down 2h: a fully sent upload is not failed",
                  (await summary(sent["id"]))["status"] == "IMPORTING" and len(held) == 8, len(held))
            check("but one whose browser stopped partway is",
                  (await summary(partial["id"]))["status"] == "FAILED")
            for job in held:
                await importer.handle(job)
            check("the worker back: every held batch saved, DONE",
                  counts(await summary(sent["id"])) == ("DONE", 7, 1, 3, 4), counts(await summary(sent["id"])))
            check("the stopped one's batches are skipped, nothing saved for it",
                  counts(await summary(partial["id"])) == ("FAILED", 0, 0, 0, 0)
                  and not await audience.exists(partial["id"]), counts(await summary(partial["id"])))

            # 7. The real queue and worker; the first try at a batch fails.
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
                # Sent while no worker runs, then two hours pass: on starting,
                # the worker checks for abandoned uploads as it starts taking
                # batches, and must not fail this one.
                queued = await send_sheet(client, "queued.csv", sheet(2, start=400), MAPPING, batch=3)
                await age(queued["id"])
                worker = asyncio.create_task(importer.run_forever())
                try:
                    for _ in range(100):
                        if (queued := await summary(queued["id"]))["status"] != "IMPORTING":
                            break
                        await asyncio.sleep(0.1)
                    check("RabbitMQ kept the batches through a 2h outage; a failed one retried: DONE",
                          counts(queued) == ("DONE", 6, 1, 2, 3) and tries == 3, (counts(queued), tries))
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)
                    channel = await importer.get_channel()
                    await channel.queue_delete(importer.QUEUE)
                    from modules.broadcasts import queue as broadcast_queue

                    await broadcast_queue.close()

            listed = (await client.get("/uploads")).json()["uploads"]
            check("GET /uploads lists them newest first", listed[0]["id"] == queued["id"])
    finally:
        await drop_audiences(owner_id)
        await sql("DELETE FROM uploads WHERE uploaded_by = :o", o=owner_id)
        await cleanup(owner_id)

    print(f"uploads: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

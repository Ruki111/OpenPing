"""Uploads: a file is saved, imported in the background, and resumable.

Checks the summary counts, that existing contacts are left alone while the
file's own values are kept per upload, that a crash resumes without counting
anything twice, that two workers on one upload don't double up, that a lost
job is requeued, and the real RabbitMQ round trip.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_uploads.py
"""

import asyncio
import tempfile
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text

from modules.environment_variable_settings import settings
from test_broadcasts_api import PASSWORD, RUN, USER, cleanup, seed, skip_rabbitmq

ADA = "919876543210"  # seeded by test_broadcasts_api.seed()
_BASE = int(RUN, 16) % 900_000 + 100_000  # numbers unique to this run


def new(i: int) -> str:
    return f"{7_000_000_000 + _BASE * 10 + i}"  # 10 digits, gets 91


def sheet(n: int, start: int = 0) -> bytes:
    """n new numbers, plus Ada under another name, a repeat and a bad row."""
    lines = ["Full Name,Mobile,Coupon"]
    lines += [f"Person {i},{new(i)},C{i}" for i in range(start, start + n)]
    lines += [f"Ada From File,+{ADA},ADA20", f"Person Again,{new(start)},AGAIN", "No Number,12,X", ",,"]
    return "\n".join(lines).encode()


MAPPING = '{"name": "Full Name", "phone_number": "Mobile"}'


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

    settings.upload_dir = tempfile.mkdtemp(prefix="openping-uploads-")
    await init_db()
    owner_id, _, (ada_id, _) = await seed()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
            assert (await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})).status_code == 200

            async def upload(body: bytes, mapping: str | None = MAPPING, name: str = "people.csv"):
                data = {"mapping": mapping} if mapping else {}
                return await client.post("/uploads", files={"file": (name, body, "text/csv")}, data=data)

            async def summary(upload_id: int) -> dict:
                return (await client.get(f"/uploads/{upload_id}")).json()["upload"]

            def counts(u: dict) -> tuple:
                return u["status"], u["rows_done"], u["invalid_rows"], u["new_contacts"], u["contacts"]

            # 1. Refused at once if the file can't be imported.
            before = (await sql("SELECT count(*) FROM uploads")).scalar_one()
            response = await upload(b"Full Name,Coupon\nAda,X\n")
            check("missing phone column: 400 straight away", response.status_code == 400, response.text)
            check("and no upload is created", (await sql("SELECT count(*) FROM uploads")).scalar_one() == before)

            # 2. Saved, queued, imported. 3 new + Ada + a repeat + a bad row;
            # the blank row isn't a row.
            response = await upload(sheet(3))
            created = response.json()["upload"]
            check("upload answers at once as IMPORTING", response.status_code == 200 and created["status"] == "IMPORTING", created)
            path = importer.file_path(created["id"], created["file_name"])
            check("the file is saved for the importer", path.exists())
            check("the import is queued", importer.publish.await_count == 1)
            await importer.run_import(created["id"])
            done = await summary(created["id"])
            check("summary: DONE, 6 rows, 1 invalid, 3 new contacts, 4 contacts",
                  counts(done) == ("DONE", 6, 1, 3, 4), counts(done))
            check("the file is deleted once imported", not path.exists())
            ada = (await sql("SELECT name FROM contacts WHERE id = :i", i=ada_id)).scalar_one()
            check("an existing contact is unchanged", ada == "Ada Lovelace", ada)
            fields = dict((await sql(
                "SELECT c.phone_digits, uc.fields FROM upload_contacts uc JOIN contacts c ON c.id = uc.contact_id "
                "WHERE uc.upload_id = :u", u=created["id"])).all())
            check("the file's own values are kept for this upload",
                  fields.get(ADA) == {"name": "Ada From File", "full_name": "Ada From File", "coupon": "ADA20"}, fields.get(ADA))
            check("a number twice in the file keeps its first row",
                  fields.get("91" + new(0), {}).get("coupon") == "C0", fields.get("91" + new(0)))
            check("running it again changes nothing", await importer.run_import(created["id"]) is None
                  and counts(await summary(created["id"])) == counts(done))

            # 3. A crash after the first chunk resumes where it stopped.
            with patch.object(importer, "CHUNK", 2):
                first = (await upload(sheet(5, start=100))).json()["upload"]
                real = importer._import_chunk
                calls = 0

                async def crash_after_one(*args):
                    nonlocal calls
                    calls += 1
                    if calls == 2:
                        raise RuntimeError("worker died")
                    return await real(*args)

                with patch.object(importer, "_import_chunk", crash_after_one):
                    try:
                        await importer.run_import(first["id"])
                    except RuntimeError:
                        pass
                halfway = await summary(first["id"])
                check("after a crash: still IMPORTING with one chunk done",
                      halfway["status"] == "IMPORTING" and halfway["rows_done"] == 2, counts(halfway))
                await importer.run_import(first["id"])
                resumed = await summary(first["id"])
                check("resumed to the same totals as an uninterrupted import",
                      counts(resumed) == ("DONE", 8, 1, 5, 6), counts(resumed))

                # 4. Two workers on one upload: nothing is counted twice.
                both = (await upload(sheet(9, start=200))).json()["upload"]
                await asyncio.gather(importer.run_import(both["id"]), importer.run_import(both["id"]))
                raced = await summary(both["id"])
                linked = (await sql("SELECT count(*) FROM upload_contacts WHERE upload_id = :u", u=both["id"])).scalar_one()
                check("two workers at once: counts match one import",
                      counts(raced) == ("DONE", 12, 1, 9, 10) and linked == 10, (counts(raced), linked))

            # 5. Nothing valid: FAILED with a reason.
            empty = (await upload(b"Full Name,Mobile\nNobody,12\n")).json()["upload"]
            await importer.run_import(empty["id"])
            failed = await summary(empty["id"])
            check("no valid rows: FAILED with a reason",
                  failed["status"] == "FAILED" and "No valid contacts" in (failed["error"] or ""), failed)

            # 6. A job that was lost is queued again once it goes stale.
            lost = (await upload(sheet(1, start=300))).json()["upload"]
            await sql("UPDATE uploads SET updated_at = now() - interval '10 minutes' WHERE id = :u", u=lost["id"])
            importer.publish.reset_mock()
            await importer.requeue_stale()
            check("a stale import is requeued", (lost["id"],) in [c.args for c in importer.publish.await_args_list])
            importer.publish.reset_mock()
            await importer.requeue_stale()
            check("and not again on the next check", importer.publish.await_count == 0)

            listed = (await client.get("/uploads")).json()["uploads"]
            check("GET /uploads lists them newest first", listed[0]["id"] == lost["id"])

            # 7. The real queue: publish, consume, DONE.
            importer.publish = AsyncMock(wraps=_real_publish)
            with patch.object(importer, "QUEUE", f"import-test-{RUN}"):
                worker = asyncio.create_task(importer.run_forever())
                try:
                    await _real_publish(lost["id"])
                    for _ in range(100):
                        if (await summary(lost["id"]))["status"] != "IMPORTING":
                            break
                        await asyncio.sleep(0.1)
                    check("through RabbitMQ: imported", (await summary(lost["id"]))["status"] == "DONE")
                finally:
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)
                    channel = await importer.get_channel()
                    await channel.queue_delete(importer.QUEUE)
                    from modules.broadcasts import queue as broadcast_queue

                    await broadcast_queue.close()
    finally:
        await sql("DELETE FROM upload_contacts WHERE upload_id IN (SELECT id FROM uploads WHERE uploaded_by = :o)", o=owner_id)
        await sql("DELETE FROM uploads WHERE uploaded_by = :o", o=owner_id)
        await cleanup(owner_id)

    print(f"uploads: {len(failures)} failure(s)")
    return len(failures)


from modules.uploads.importer import publish as _real_publish  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

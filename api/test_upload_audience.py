"""An upload's audience lives in Redis until no broadcast needs it.

Checks that a broadcast sends from the Redis list, that cleanup deletes the
list as soon as every broadcast on the upload is done (an unused upload after
7 days), that an
EXPIRED upload can't be sent to or resumed while its finished broadcast still
lists its recipients (from ClickHouse), and that a list lost from Redis fails
the broadcast instead of completing it with nobody sent.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_upload_audience.py
"""

import asyncio
from unittest.mock import patch

import httpx
from sqlalchemy import text

from modules.environment_variable_settings import settings
from modules.uploads import audience, importer
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, drop_clickhouse, seed, skip_rabbitmq,
    use_clickhouse,
)


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    settings.meta_access_token = "stub-token"
    settings.meta_waba_id = f"waba-{RUN}"
    settings.meta_phone_number_id = f"pnid-{RUN}"
    import main
    skip_rabbitmq()
    from modules.db import engine, init_db

    await init_db()
    await use_clickhouse("openping_tests_audience")
    owner_id, template_id, ids = await seed()
    failures = []
    stub = SendStub()

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def sql(statement, **params):
        async with engine.begin() as conn:
            return await conn.execute(text(statement), params)

    async def age(upload_id, days=8):
        """As if the upload and its broadcasts last changed `days` ago."""
        await sql("UPDATE uploads SET updated_at = now() - make_interval(days => :d) WHERE id = :u", d=days, u=upload_id)
        await sql("UPDATE broadcasts SET updated_at = now() - make_interval(days => :d) WHERE upload_id = :u",
                  d=days, u=upload_id)

    try:
        with patch.object(whatsapp, "send_template_message", side_effect=stub.send):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                assert (await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})).status_code == 200

                async def create(**body):
                    return await client.post("/broadcasts", json={
                        "name": "Audience", "template_id": template_id, "variables": VARIABLES, **body})

                # Sent from the Redis list.
                response = await create(contact_ids=ids)
                bid = response.json()["broadcast"]["id"]
                upload_id = response.json()["broadcast"]["upload_id"]
                check("the selected contacts are in Redis, not Postgres",
                      await audience.page(upload_id, limit=10) == sorted(ids)
                      and (await sql("SELECT to_regclass('upload_contacts')")).scalar_one() is None)
                await drain()
                detail = (await client.get(f"/broadcasts/{bid}")).json()
                check("it sends to everyone on the list", detail["counts"] == {"SENT": len(ids)}, detail["counts"])

                # Kept while a broadcast on it can still send.
                paused = (await create(upload_id=upload_id)).json()["broadcast"]["id"]
                await sql("UPDATE broadcasts SET status = 'PAUSED' WHERE id = :b", b=paused)
                await age(upload_id)
                await importer.cleanup()
                check("a PAUSED broadcast on the upload keeps it, however old",
                      await audience.exists(upload_id)
                      and (await sql("SELECT status FROM uploads WHERE id = :u", u=upload_id)).scalar_one() == "DONE")

                # Deleted as soon as every broadcast on it is done.
                await sql("UPDATE broadcasts SET status = 'CANCELLED', updated_at = now() WHERE id = :b", b=paused)
                check("cleanup expires it as soon as its broadcasts are done", await importer.cleanup() >= 1)
                check("its list is gone from Redis and the upload is EXPIRED",
                      not await audience.exists(upload_id)
                      and (await sql("SELECT status FROM uploads WHERE id = :u", u=upload_id)).scalar_one() == "EXPIRED")

                # An upload nobody has sent to yet: kept for 7 days.
                unused = (await sql(
                    "INSERT INTO uploads (file_name, uploaded_by, status, columns, rows_done, contacts, invalid_rows, "
                    "new_contacts, created_at, updated_at) VALUES ('unused.csv', :o, 'DONE', '[\"name\"]', 1, 1, 0, 0, "
                    "now(), now()) RETURNING id", o=owner_id)).scalar_one()
                await audience.add(unused, [(ids[0], {"name": "Unused"})])
                await importer.cleanup()
                check("an upload not used yet keeps its list", await audience.exists(unused))
                await age(unused)
                await importer.cleanup()
                check("and loses it 7 days after its import", not await audience.exists(unused))

                detail = (await client.get(f"/broadcasts/{bid}")).json()
                check("the finished broadcast still lists its recipients, from ClickHouse",
                      sorted(r["contact_id"] for r in detail["recipients"]) == sorted(ids)
                      and all(r["status"] == "SENT" for r in detail["recipients"]), detail["recipients"])
                response = await create(upload_id=upload_id)
                check("an EXPIRED upload can't be sent to again",
                      response.status_code == 409 and "upload the file again" in response.text, response.text)
                response = await client.post(f"/broadcasts/{bid}/retry?include_unknown=true")
                check("nor its broadcast resumed",
                      response.status_code == 409 and "upload the file again" in response.text, response.text)

                # Lost from Redis while still needed: FAILED, never COMPLETED.
                response = await create(contact_ids=ids)
                lost = response.json()["broadcast"]
                await audience.drop(lost["upload_id"])
                calls = len(stub.calls)
                await drain()
                detail = (await client.get(f"/broadcasts/{lost['id']}")).json()["broadcast"]
                check("a list lost from Redis fails the broadcast instead of completing it",
                      detail["status"] == "FAILED" and "contact list is missing" in (detail["error"] or "")
                      and len(stub.calls) == calls, detail)
    finally:
        await cleanup(owner_id)
        await drop_clickhouse("openping_tests_audience")

    print(f"upload audience: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

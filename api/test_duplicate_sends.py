"""A repeated create request makes one broadcast; a broadcast holds a number once.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_duplicate_sends.py
"""

import asyncio

import httpx
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from modules.environment_variable_settings import settings
from test_broadcasts_api import PASSWORD, RUN, USER, VARIABLES, cleanup, seed, skip_rabbitmq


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
    owner_id, template_id, contact_ids = await seed()
    failures = []

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def scalar(statement: str, **params):
        async with engine.connect() as conn:
            return (await conn.execute(text(statement), params)).scalar_one()

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
            response = await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})
            assert response.status_code == 200, response.text

            def create(key=None):
                return client.post(
                    "/broadcasts",
                    json={"name": "Twice", "template_id": template_id, "contact_ids": contact_ids, "variables": VARIABLES},
                    headers={"Idempotency-Key": key} if key else {},
                )

            async def broadcasts() -> int:
                return await scalar("SELECT count(*) FROM broadcasts WHERE owner_id = :o", o=owner_id)

            before = await broadcasts()
            first, again = await create(f"key-{RUN}"), await create(f"key-{RUN}")
            check("same key twice: both 200", first.status_code == again.status_code == 200, (first.text, again.text))
            bid = first.json()["broadcast"]["id"]
            check("same key twice: the same broadcast back", again.json()["broadcast"]["id"] == bid)
            check("same key twice: one broadcast created", await broadcasts() == before + 1)
            check(
                "same key twice: its contacts saved once",
                await scalar("SELECT count(*) FROM upload_contacts uc JOIN broadcasts b ON b.upload_id = uc.upload_id "
                             "WHERE b.id = :b", b=bid) == first.json()["broadcast"]["total"] == 2,
            )

            racing = await asyncio.gather(*(create(f"race-{RUN}") for _ in range(5)))
            ids = {r.json()["broadcast"]["id"] for r in racing if r.status_code == 200}
            check("five concurrent requests, one key: all 200", all(r.status_code == 200 for r in racing),
                  [r.status_code for r in racing])
            check("five concurrent requests, one key: one broadcast", len(ids) == 1 and await broadcasts() == before + 2, ids)

            plain = [await create(), await create()]
            check("no key: each request is its own broadcast",
                  len({r.json()["broadcast"]["id"] for r in plain}) == 2 and await broadcasts() == before + 4)

            check("an over-long key is refused", (await create("k" * 201)).status_code == 400)
            check("no stray uploads from requests that lost the race",
                  await scalar("SELECT count(*) FROM uploads WHERE uploaded_by = :o", o=owner_id) == await broadcasts())

        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text("INSERT INTO upload_contacts (upload_id, contact_id, fields) "
                         "SELECT upload_id, contact_id, fields FROM upload_contacts WHERE upload_id = "
                         "(SELECT upload_id FROM broadcasts WHERE id = :b) LIMIT 1"),
                    {"b": bid},
                )
            duplicate_refused = False
        except IntegrityError:
            duplicate_refused = True
        check("the database refuses a contact twice in one upload", duplicate_refused)
    finally:
        await cleanup(owner_id)

    print(f"duplicate sends: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

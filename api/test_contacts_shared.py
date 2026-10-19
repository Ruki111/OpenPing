"""Contacts are one per phone number, shared by every user.

Checks the phone rules, the merge of numbers stored twice, and that adding a
number that exists leaves the stored contact unchanged. Imports: test_uploads.py.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_contacts_shared.py
"""

import asyncio

import httpx
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.auth.security import hash_password

from modules.contacts.parser import normalize_phone
from modules.environment_variable_settings import settings
from modules.user.model import User
from modules.user_roles.service import get_or_create_admin_role
from test_broadcasts_api import PASSWORD, USER, cleanup, seed, skip_rabbitmq

ADA = "919876543210"  # seeded by test_broadcasts_api.seed()


def check_phone_rules(check) -> None:
    def phone(code, number):
        found = normalize_phone(code, number)
        return found and found["country_code"] + found["number"]

    check("10 digits, no code: the default 91 is added", phone("", "98765 43210") == ADA)
    check("a leading 0 is dropped before adding 91", phone("", "09876543210") == ADA)
    check("+ means it has a code: kept as written", phone("", "+44 7911 123456") == "447911123456")
    check("00 means it has a code too", phone("", "0044 7911 123456") == "447911123456")
    check("+ wins over the country code column", phone("91", "+919876543210") == ADA)
    check("already 12 digits: 91 is not added again", phone("", "919876543210") == ADA)
    check("a country code column is used as given", phone("+1", "415 555 2671") == "14155552671")
    check("too short is refused", phone("", "12345") is None)
    check("more than 15 digits is refused", phone("", "+1234567890123456") is None)
    check("empty is refused", phone("", "") is None)
    original = settings.default_country_code
    settings.default_country_code = "1"
    try:
        check("the default code is a setting", phone("", "4155552671") == "14155552671")
    finally:
        settings.default_country_code = original


async def run() -> int:
    if not settings.database_url.rsplit("/", 1)[-1].startswith("openping_tests"):
        raise RuntimeError("Set DATABASE_URL to the isolated openping_tests database")
    import main
    skip_rabbitmq()
    from modules.db import engine, init_db

    failures = []

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def sql(statement: str, **params):
        async with engine.begin() as conn:
            return await conn.execute(text(statement), params)

    check_phone_rules(check)
    await init_db()
    owner_id, _, (ada_id, _) = await seed()
    other_email = f"other-{USER['email']}"
    try:
        # 1. Numbers stored twice before this change are merged on startup,
        # into the oldest contact, and send lists follow.
        await sql("DROP INDEX uq_contacts_phone_digits")
        twin = (await sql(
            "INSERT INTO contacts (name, phone, created_by) VALUES "
            "('Ada Twin', '{\"country_code\": \"+91\", \"number\": \"98765-43210\"}', :o) RETURNING id",
            o=owner_id,
        )).scalar_one()
        broadcast = (await sql(
            "INSERT INTO broadcasts (owner_id, name, template_id, template_name, language, category, variables, status, total, "
            "created_at, updated_at, run_after) SELECT :o, 'merge', id, name, language, category, '{}', 'COMPLETED', 1, "
            "now(), now(), now() "
            "FROM templates WHERE owner_id = :o LIMIT 1 RETURNING id", o=owner_id,
        )).scalar_one()
        await sql("INSERT INTO broadcast_recipients (broadcast_id, contact_id, phone, status, updated_at) "
                  "VALUES (:b, :c, :p, 'SENT', now())", b=broadcast, c=twin, p=ADA)
        await init_db()
        rows = (await sql("SELECT id, name FROM contacts WHERE phone_digits = :p", p=ADA)).all()
        check("startup merges a number stored twice into the oldest contact",
              [tuple(r) for r in rows] == [(ada_id, "Ada Lovelace")], rows)
        moved = (await sql("SELECT contact_id FROM broadcast_recipients WHERE broadcast_id = :b", b=broadcast)).scalar_one()
        check("the send list points at the kept contact", moved == ada_id, moved)
        check("startup twice changes nothing", await init_db() is None)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
            assert (await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})).status_code == 200

            # 2. Adding a number that exists returns the stored contact as is.
            response = await client.post("/contacts", json={
                "name": "Someone Else", "phone": {"country_code": "", "number": "098765 43210"},
            })
            body = response.json()
            check("adding an existing number: 200, 'already exists'",
                  response.status_code == 200 and body["message"] == "Contact already exists", body)
            check("the stored contact is unchanged",
                  body["contact"]["id"] == ada_id and body["contact"]["name"] == "Ada Lovelace", body)
            response = await client.post("/contacts", json={"name": "Bad", "phone": {"country_code": "", "number": "123"}})
            check("an unusable number is refused with 400", response.status_code == 400, response.text)

            check("the database refuses a number twice", await _refused(sql, owner_id))

        # 3. Another user sees the same contacts.
        async with AsyncSession(engine) as session:
            role = await get_or_create_admin_role(session)
            session.add(User(**{**USER, "email": other_email}, password=hash_password(PASSWORD), role_id=role.id))
            await session.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as other:
            response = await other.post("/auth/login", json={"email": other_email, "password": PASSWORD})
            assert response.status_code == 200, response.text
            found = (await other.get("/contacts", params={"q": ADA[2:]})).json()["contacts"]
            check("another user finds the same contact", [c["id"] for c in found] == [ada_id], found)
    finally:
        await sql("DELETE FROM users WHERE email = :e", e=other_email)
        await cleanup(owner_id)

    print(f"shared contacts: {len(failures)} failure(s)")
    return len(failures)


async def _refused(sql, owner_id: int) -> bool:
    try:
        await sql("INSERT INTO contacts (name, phone, created_by) VALUES "
                  "('Dup', '{\"country_code\": \"91\", \"number\": \"9876543210\"}', :o)", o=owner_id)
    except Exception:
        return True
    return False


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

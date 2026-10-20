"""Broadcast speed follows Meta's limit for the number, and results are kept
as they come back.

Checks that Meta is asked for the number's throughput before sending, that the
rate limiter holds the send rate under it (and under BROADCAST_RATE_LIMIT),
that an unknown level is treated as the slowest, and that a worker dying
mid-chunk leaves UNKNOWN only the results it hadn't recorded yet.

    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/openping_tests \
        .venv/bin/python test_broadcast_pacing.py
"""

import asyncio
import time
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts import pacing, sender
from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp
from test_broadcasts_api import (
    PASSWORD, RUN, USER, VARIABLES, SendStub, cleanup, drain, drop_clickhouse, seed,
    skip_rabbitmq, use_clickhouse,
)

N = 40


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
    await use_clickhouse("openping_tests_pacing")
    owner_id, template_id, _ = await seed()
    failures = []
    stub = SendStub()

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async with AsyncSession(engine) as session:
        contacts = [Contact(name=f"Pace {i}", phone={"country_code": "91", "number": f"6{int(RUN, 16) % 10**5:05d}{i:04d}"},
                            created_by=owner_id) for i in range(N)]
        session.add_all(contacts)
        await session.flush()
        ids = [c.id for c in contacts]
        await session.commit()

    try:
        with patch.object(whatsapp, "send_template_message", side_effect=stub.send):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://tests") as client:
                assert (await client.post("/auth/login", json={"email": USER["email"], "password": PASSWORD})).status_code == 200

                async def broadcast() -> int:
                    response = await client.post("/broadcasts", json={
                        "name": "Paced", "template_id": template_id, "contact_ids": ids, "variables": VARIABLES})
                    assert response.status_code == 200, response.text
                    return response.json()["broadcast"]["id"]

                async def timed_send(level, *, rate_limit=0.0) -> float:
                    pacing._levels.clear()
                    asked = AsyncMock(return_value=level)
                    settings.broadcast_rate_limit = rate_limit
                    with patch.object(whatsapp, "get_throughput_level", asked):
                        bid = await broadcast()
                        start = time.monotonic()
                        await drain()
                        elapsed = time.monotonic() - start
                    settings.broadcast_rate_limit = 0
                    detail = (await client.get(f"/broadcasts/{bid}")).json()
                    check(f"[{level}, cap {rate_limit or 'none'}] Meta asked for this number's throughput first",
                          asked.await_args_list[0].args == (settings.meta_phone_number_id,), asked.await_args_list)
                    check(f"[{level}, cap {rate_limit or 'none'}] everyone sent", detail["counts"] == {"SENT": N}, detail["counts"])
                    return elapsed

                # N sends are N-1 gaps of 1/rate.
                elapsed = await timed_send("STANDARD")
                check(f"STANDARD (80/s, sent at 72/s): {N} sends take at least {(N - 1) / 72:.2f}s",
                      elapsed >= (N - 1) / 72 * 0.95, round(elapsed, 2))
                elapsed = await timed_send("HIGH")
                check("HIGH (1,000/s): the same sends take a fraction of that", elapsed < (N - 1) / 72 / 2, round(elapsed, 2))
                elapsed = await timed_send("HIGH", rate_limit=50)
                check("BROADCAST_RATE_LIMIT=50 caps even an upgraded number",
                      elapsed >= (N - 1) / 50 * 0.95, round(elapsed, 2))
                elapsed = await timed_send(None)
                check("Meta not answering: the slowest level (20/s, sent at 18/s)",
                      elapsed >= (N - 1) / 18 * 0.95, round(elapsed, 2))

                # A worker dies mid-chunk after some results were recorded:
                # only the rest become UNKNOWN, and nobody is sent twice.
                pacing._levels.clear()
                gate = asyncio.Event()
                sent_before = len(stub.calls)

                async def stall_after(**kw):
                    if len(stub.calls) - sent_before >= 25:
                        await gate.wait()  # never set: the worker "dies" here
                    return await stub.send(**kw)

                bid = await broadcast()
                with patch.object(sender, "_FLUSH", 10), patch.object(
                    whatsapp, "send_template_message", side_effect=stall_after
                ), patch.object(sender, "_hand_back", AsyncMock()):  # a SIGKILL doesn't hand back
                    worker = asyncio.create_task(sender.run_broadcast(bid))
                    for _ in range(100):
                        await asyncio.sleep(0.05)
                        if len(stub.calls) - sent_before >= 25:
                            break
                    await asyncio.sleep(0.3)
                    recorded_before_death = (await client.get(f"/broadcasts/{bid}")).json()["counts"].get("SENT", 0)
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)
                check("results were recorded during the chunk, not only at its end",
                      recorded_before_death >= 20, recorded_before_death)
                async with engine.begin() as conn:
                    in_flight = (await conn.execute(text("SELECT in_flight FROM broadcasts WHERE id = :b"), {"b": bid})).scalar_one()
                    await conn.execute(text("UPDATE broadcasts SET updated_at = now() - interval '10 minutes' WHERE id = :b"), {"b": bid})
                check("the dead worker left its chunk in flight", len(in_flight) == N, len(in_flight))
                calls = len(stub.calls)
                await drain()
                detail = (await client.get(f"/broadcasts/{bid}")).json()
                check("after recovery: only the unrecorded ones are UNKNOWN",
                      detail["counts"] == {"SENT": recorded_before_death, "IN_FLIGHT": N - recorded_before_death},
                      detail["counts"])
                check("and nobody was sent twice", len(stub.calls) == calls, len(stub.calls) - calls)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM broadcasts WHERE owner_id = :o"), {"o": owner_id})
        await cleanup(owner_id)
        await drop_clickhouse("openping_tests_pacing")

    print(f"broadcast pacing: {len(failures)} failure(s)")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))

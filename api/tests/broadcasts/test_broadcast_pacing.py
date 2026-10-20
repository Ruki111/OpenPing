"""Verify throughput, rolling daily limits, and crash recovery with mocked sends. Requires
DATABASE_URL naming an openping_tests database."""

import asyncio
import time
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts import pacing, sender
from modules.contacts.model import Contact
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp
from tests.broadcasts.test_broadcasts_api import (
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

                def limits(throughput="STANDARD", *, biz_app=False, daily="TIER_UNLIMITED"):
                    return {"throughput": throughput, "is_on_biz_app": biz_app, "messaging_limit": daily}

                async def timed_send(label, answer, *, rate_limit=0.0) -> float:
                    pacing._limits.clear()
                    asked = AsyncMock(return_value=answer) if not isinstance(answer, Exception) else AsyncMock(side_effect=answer)
                    settings.broadcast_rate_limit = rate_limit
                    with patch.object(whatsapp, "get_sending_limits", asked):
                        bid = await broadcast()
                        start = time.monotonic()
                        await drain()
                        elapsed = time.monotonic() - start
                    settings.broadcast_rate_limit = 0
                    detail = (await client.get(f"/broadcasts/{bid}")).json()
                    check(f"[{label}] Meta asked for this number's limits first",
                          asked.await_args_list[0].args == (settings.meta_phone_number_id,), asked.await_args_list)
                    check(f"[{label}] everyone sent", detail["counts"] == {"SENT": N}, detail["counts"])
                    return elapsed

                # N sends are N-1 gaps of 1/rate.
                elapsed = await timed_send("STANDARD", limits())
                check(f"STANDARD (80/s, sent at 72/s): {N} sends take at least {(N - 1) / 72:.2f}s",
                      elapsed >= (N - 1) / 72 * 0.95, round(elapsed, 2))
                elapsed = await timed_send("unrecognised level", limits("SOMETHING_NEW"))
                check("an undocumented level is never sent faster than STANDARD",
                      elapsed >= (N - 1) / 72 * 0.95, round(elapsed, 2))
                elapsed = await timed_send("Business app", limits(biz_app=True))
                check("a number shared with the WhatsApp Business app: 20/s, sent at 18/s",
                      elapsed >= (N - 1) / 18 * 0.95, round(elapsed, 2))
                elapsed = await timed_send("cap 50", limits(), rate_limit=50)
                check("BROADCAST_RATE_LIMIT=50 lowers it", elapsed >= (N - 1) / 50 * 0.95, round(elapsed, 2))
                elapsed = await timed_send("no answer", whatsapp.MetaApiError(500, {"error": {"message": "down"}}))
                check("Meta not answering: the lowest documented throughput (20/s, sent at 18/s)",
                      elapsed >= (N - 1) / 18 * 0.95, round(elapsed, 2))

                # --- Meta's daily messaging limit ---------------------------
                async def answer(daily):
                    pacing._limits.clear()
                    return patch.object(whatsapp, "get_sending_limits", AsyncMock(return_value=limits(daily=daily)))

                with await answer("TIER_2K"):
                    shown = (await client.get("/broadcasts/allowance")).json()
                check("GET /broadcasts/allowance shows the limit and what's left",
                      (shown["known"], shown["limit"], shown["available"]) == (True, 2000, 2000 - shown["used"]), shown)

                # Fewer people allowed per day than the broadcast has: refused.
                before = (await client.get("/broadcasts")).json()["total"]
                with await answer("TIER_30"):
                    response = await client.post("/broadcasts", json={
                        "name": "Too big", "template_id": template_id, "contact_ids": ids, "variables": VARIABLES})
                check("more people than the daily limit allows: refused with a clear reason",
                      response.status_code == 409 and "allows this WhatsApp account 30 different people" in response.text,
                      response.text[:300])
                check("and nothing was created", (await client.get("/broadcasts")).json()["total"] == before)

                # 230 distinct recipients in the rolling window; duplicate events count once and 50
                # older recipients are excluded.
                from modules.analytics import clickhouse
                from modules.broadcasts import allowance

                def accepted(broadcast_id, contact_id, when):
                    return {"broadcast_id": broadcast_id, "contact_id": contact_id,
                            "message_id": f"wamid.used.{broadcast_id}.{contact_id}", "status": "ACCEPTED",
                            "status_rank": 1, "source": "api", "phone_number_id": "", "event_ts": when,
                            "received_ts": when, "error_code": None, "error": None, "pricing_category": None}

                used_before = await allowance.used_last_24h()
                now, yesterday = utcnow(), utcnow() - timedelta(hours=25)
                await clickhouse.insert("message_events",
                    [accepted(999_999_999, 10**9 + i, now) for i in range(230)]
                    + [accepted(999_999_998, 10**9 + i, now) for i in range(100)]
                    + [accepted(999_999_999, 10**9 + i, now) for i in range(30)]
                    + [accepted(999_999_997, 2 * 10**9 + i, yesterday) for i in range(50)])
                used = await allowance.used_last_24h()
                check("used counts each person once, only within the last 24 hours",
                      used - used_before == 230, used - used_before)

                # The limit fits, but today's is mostly used: it waits.
                calls = len(stub.calls)
                with await answer("TIER_250"):
                    response = await client.post("/broadcasts", json={
                        "name": "Later", "template_id": template_id, "contact_ids": ids, "variables": VARIABLES})
                    waiting = response.json()["broadcast"]["id"]
                    check("fits the limit but not what's left today: created, with a warning",
                          response.status_code == 200 and "wait for Meta's daily limit" in response.json()["message"],
                          response.text[:300])
                    await drain()
                    detail = (await client.get(f"/broadcasts/{waiting}")).json()
                    check("and it waits instead of sending, saying why and when it checks again",
                          len(stub.calls) == calls and detail["broadcast"]["status"] == "QUEUED"
                          and "Waiting for Meta's daily limit" in (detail["broadcast"]["error"] or "")
                          and "are left and this broadcast needs 40" in detail["broadcast"]["error"], detail["broadcast"])
                    # Each recheck while there's still no room: waits again, sends nothing.
                    for _ in range(3):
                        async with engine.begin() as conn:
                            await conn.execute(text("UPDATE broadcasts SET run_after = now() WHERE id = :b"), {"b": waiting})
                        await drain()
                    detail = (await client.get(f"/broadcasts/{waiting}")).json()
                    check("rechecked three times without room: still waiting, nothing sent",
                          len(stub.calls) == calls and detail["broadcast"]["status"] == "QUEUED", detail["broadcast"])
                with await answer("TIER_UNLIMITED"):
                    async with engine.begin() as conn:
                        await conn.execute(text("UPDATE broadcasts SET run_after = now() WHERE id = :b"), {"b": waiting})
                    await drain()
                    await drain()  # a later pass finds nothing left to send
                detail = (await client.get(f"/broadcasts/{waiting}")).json()
                check("once there's room it sends, everyone exactly once, and the wait note is cleared",
                      detail["counts"] == {"SENT": N} and len(stub.calls) - calls == N
                      and detail["broadcast"]["status"] == "COMPLETED" and not detail["broadcast"]["error"],
                      (detail["counts"], len(stub.calls) - calls, detail["broadcast"]["status"], detail["broadcast"]["error"]))

                # The limit dropped between create and send: paused, not sent.
                later = (utcnow() + timedelta(hours=1)).isoformat()
                with await answer("TIER_UNLIMITED"):
                    response = await client.post("/broadcasts", json={
                        "name": "Scheduled", "template_id": template_id, "contact_ids": ids, "variables": VARIABLES,
                        "scheduled_at": later})
                scheduled = response.json()["broadcast"]["id"]
                calls = len(stub.calls)
                with await answer("TIER_30"):
                    async with engine.begin() as conn:
                        await conn.execute(text("UPDATE broadcasts SET run_after = now() WHERE id = :b"), {"b": scheduled})
                    await drain()
                detail = (await client.get(f"/broadcasts/{scheduled}")).json()
                check("checked again when it starts: over the limit now, so PAUSED with the reason",
                      len(stub.calls) == calls and detail["broadcast"]["status"] == "PAUSED"
                      and "Split it" in (detail["broadcast"]["error"] or ""), detail["broadcast"])

                # Meta's limit unreadable: sent anyway, and the response says so.
                pacing._limits.clear()
                with patch.object(whatsapp, "get_sending_limits", AsyncMock(side_effect=RuntimeError("down"))):
                    response = await client.post("/broadcasts", json={
                        "name": "Unknown", "template_id": template_id, "contact_ids": ids, "variables": VARIABLES})
                    check("daily limit unreadable: created, with a note that it wasn't checked",
                          response.status_code == 200 and "couldn't be checked" in response.json()["message"], response.text[:300])
                    await drain()
                detail = (await client.get(f"/broadcasts/{response.json()['broadcast']['id']}")).json()
                check("and sent anyway, at the lowest documented speed", detail["counts"] == {"SENT": N}, detail["counts"])
                pacing._limits.clear()

                # The sender chose "send what fits, skip the rest".
                async def skipping(daily, label):
                    calls = len(stub.calls)
                    with await answer(daily):
                        response = await client.post("/broadcasts", json={
                            "name": label, "template_id": template_id, "contact_ids": ids, "variables": VARIABLES,
                            "on_limit": "skip"})
                        assert response.status_code == 200, response.text
                        await drain()
                    detail = (await client.get(f"/broadcasts/{response.json()['broadcast']['id']}")).json()
                    return response.json()["message"], detail, len(stub.calls) - calls

                fits = 15
                message, detail, sent = await skipping(f"TIER_{await allowance.used_last_24h() + fits}", "Some fit")
                check(f"skip: room for {fits} today, so {fits} sent and the rest SKIPPED, then COMPLETED",
                      sent == fits and detail["counts"] == {"SENT": fits, "SKIPPED": N - fits}
                      and detail["broadcast"]["status"] == "COMPLETED" and "skipped" in message,
                      (sent, detail["counts"], detail["broadcast"]["status"], detail["broadcast"]["error"], message))
                message, detail, sent = await skipping("TIER_30", "Over")
                check("skip: over the full limit is created, not refused; nothing left today, so all SKIPPED",
                      sent == 0 and detail["counts"] == {"SKIPPED": N} and detail["broadcast"]["status"] == "COMPLETED",
                      (sent, detail["counts"], detail["broadcast"]["status"]))

                # A worker dies mid-chunk after some results were recorded:
                # only the rest become UNKNOWN, and nobody is sent twice.
                pacing._limits.clear()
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

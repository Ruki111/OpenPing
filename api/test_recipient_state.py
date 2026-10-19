"""recipient_state gives the same per-recipient status as the raw events.

Checked with duplicates, late and out-of-order events, many unmerged parts,
and again after background merges. ClickHouse only, in its own database.

    cd api && .venv/bin/python test_recipient_state.py
"""

import asyncio
import json
import random

from modules.analytics import clickhouse
from modules.analytics.model import RANKS
from modules.broadcasts.controller import _REPORT

CH_DB = "openping_tests_state"
OWNER, BROADCAST, RECIPIENTS = 7, 70, 3000
LIVE = ["ACCEPTED", "SENT", "DELIVERED", "READ", "PLAYED", "FAILED"]
RANK_ZERO = ["PENDING", "UNKNOWN", "SKIPPED"]
# The report's names for event statuses, as in GET /broadcasts/{id}.
NAME = {"ACCEPTED": "SENT", "PLAYED": "READ", "UNKNOWN": "IN_FLIGHT"}


def code(status: str) -> int:
    rank = RANKS.get(status, 0)
    return rank * 4 if rank else {"SKIPPED": 2, "UNKNOWN": 1}.get(status, 0)


def row(recipient: int, status: str, second: int, owner: int = OWNER) -> dict:
    return {
        "owner_id": owner, "broadcast_id": BROADCAST, "recipient_id": recipient,
        "phone_number_id": "pnid", "template_name": "t", "phone": str(recipient),
        "message_id": f"wamid.{recipient}", "status": status, "status_rank": RANKS.get(status, 0),
        "source": "webhook", "event_ts": f"2026-10-19 10:{second // 60:02d}:{second % 60:02d}.000",
        "received_ts": "2026-10-19 11:00:00.000", "error_code": None, "error": None, "pricing_category": None,
    }


async def main() -> None:
    failures = []

    def check(label, condition, detail=None):
        failures.extend([] if condition else [label])
        print(("ok   " if condition else "FAIL ") + label + ("" if condition or detail is None else f": {detail}"))

    async def q(sql: str, **params) -> str:
        return (await clickhouse.execute(sql, params=params)).strip()

    async def insert(rows: list[dict]) -> None:
        await clickhouse.execute(
            "INSERT INTO message_events FORMAT JSONEachRow", content="\n".join(map(json.dumps, rows))
        )

    async def report() -> dict:
        """The endpoint's exact query."""
        out = await q(_REPORT, owner=OWNER, broadcast=BROADCAST)
        return {clickhouse.STATES[int(s)]: int(c) for s, c in (line.split("\t") for line in out.splitlines())}

    async def from_events() -> dict:
        """Independent answer: reduce the raw events, as step 5's report did."""
        out = await q(
            "SELECT status, count() FROM (SELECT recipient_id, argMax(status, status_rank) AS status "
            "FROM message_events WHERE owner_id = {o:UInt64} AND broadcast_id = {b:UInt64} "
            "GROUP BY recipient_id) GROUP BY status", o=OWNER, b=BROADCAST,
        )
        counts = {}
        for line in out.splitlines():
            status, count = line.split("\t")
            counts[NAME.get(status, status)] = counts.get(NAME.get(status, status), 0) + int(count)
        return counts

    clickhouse.DATABASE = "default"
    await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")
    await clickhouse.execute(f"CREATE DATABASE {CH_DB}")
    clickhouse.DATABASE = CH_DB
    try:
        # 1. History that predates the view is filled in at startup.
        await clickhouse.execute(clickhouse._SCHEMA[0])
        await insert([row(1, "ACCEPTED", 1), row(1, "READ", 5), row(2, "FAILED", 2), row(3, "SKIPPED", 1)])
        assert await clickhouse.init_clickhouse()
        check("existing events fill recipient_state on first start",
              await report() == {"READ": 1, "FAILED": 1, "SKIPPED": 1})
        assert await clickhouse.init_clickhouse()
        check("a second start doesn't fill it again", await q("SELECT count() FROM recipient_state") == "3")
        await clickhouse.execute("TRUNCATE TABLE message_events")
        await clickhouse.execute("TRUNCATE TABLE recipient_state")

        # 2. Late and out-of-order webhooks for one recipient each.
        await insert([row(1, "READ", 10), row(1, "SENT", 5), row(1, "DELIVERED", 7)])      # sent arrives last
        await insert([row(2, "FAILED", 10), row(2, "DELIVERED", 12)])                      # delivery beats failure
        await insert([row(3, "DELIVERED", 10), row(3, "FAILED", 20)])                      # late failure loses
        await insert([row(4, "UNKNOWN", 1), row(4, "ACCEPTED", 3)])                        # unknown, then accepted
        await insert([row(5, "PLAYED", 9)])                                                # played counts as read
        check("late and reordered events keep the strongest status",
              await report() == {"READ": 2, "DELIVERED": 2, "SENT": 1})
        await clickhouse.execute("TRUNCATE TABLE message_events")
        await clickhouse.execute("TRUNCATE TABLE recipient_state")

        # 3. Random histories with duplicates, in many parts, merges stopped.
        rng = random.Random(20261019)
        expected: dict[int, int] = {}
        events = []
        for recipient in range(1, RECIPIENTS + 1):
            history = rng.sample(LIVE, rng.randint(0, 4))
            if not history or rng.random() < 0.1:
                history.append(rng.choice(RANK_ZERO))  # at most one rank-0 status, as in practice
            for status in history:
                second = rng.randint(0, 3599)
                for _ in range(rng.choice([1, 1, 2, 3])):  # Meta duplicates and relay replays
                    events.append(row(recipient, status, second))
            expected[recipient] = max(code(s) for s in history)
        rng.shuffle(events)
        await clickhouse.execute("SYSTEM STOP MERGES recipient_state")
        await clickhouse.execute("SYSTEM STOP MERGES message_events")
        for start in range(0, len(events), 500):
            await insert(events[start:start + 500])
        # Another owner's identical recipient ids must not leak in.
        await insert([row(r, "READ", 1, owner=OWNER + 1) for r in range(1, 50)])

        want: dict[str, int] = {}
        for value in expected.values():
            want[clickhouse.STATES[value]] = want.get(clickhouse.STATES[value], 0) + 1
        parts = int(await q("SELECT count() FROM system.parts WHERE database = currentDatabase() AND table = 'recipient_state' AND active"))
        check(f"{len(events)} events, {RECIPIENTS} recipients, in {parts} unmerged parts", parts > 10)
        before = await report()
        check("before merges: report matches the expected statuses", before == want, (before, want))
        check("before merges: report matches reducing the raw events", before == await from_events())
        check(
            "before merges: the table really holds more rows than recipients",
            int(await q("SELECT count() FROM recipient_state WHERE owner_id = {o:UInt64}", o=OWNER)) > RECIPIENTS,
        )

        await clickhouse.execute("SYSTEM START MERGES recipient_state")
        await clickhouse.execute("SYSTEM START MERGES message_events")
        await clickhouse.execute("OPTIMIZE TABLE recipient_state FINAL")
        await clickhouse.execute("OPTIMIZE TABLE message_events FINAL")
        after = await report()
        check("after merges: report unchanged", after == want, (after, want))
        check("after merges: still matches the raw events", after == await from_events())
        check(
            "after merges: exactly one row per recipient",
            await q("SELECT count() FROM recipient_state WHERE owner_id = {o:UInt64}", o=OWNER) == str(RECIPIENTS),
        )
        per_recipient = await q(
            "SELECT recipient_id, state FROM recipient_state WHERE owner_id = {o:UInt64} ORDER BY recipient_id", o=OWNER,
        )
        stored = {int(r): int(s) for r, s in (line.split("\t") for line in per_recipient.splitlines())}
        check("after merges: every recipient's stored state is the expected one", stored == expected)

        # 4. A replay of every event after merging changes nothing.
        await insert(events)
        check("full replay after merges: report unchanged", await report() == want)
    finally:
        await clickhouse.execute("SYSTEM START MERGES")
        clickhouse.DATABASE = "default"
        await clickhouse.execute(f"DROP DATABASE IF EXISTS {CH_DB}")

    print(f"recipient state: {len(failures)} failure(s)")
    raise SystemExit(len(failures))


if __name__ == "__main__":
    asyncio.run(main())

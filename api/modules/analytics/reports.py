"""Broadcast reads served from ClickHouse's message_events.

A contact's status in a broadcast is its strongest row (clickhouse.STATE),
counted straight from the table: no pre-counted copy until a measurement says
it's needed. See docs/Messaging/upload-based-sending.md.
"""

import json

from modules.analytics import clickhouse

_COUNTS = f"""
    SELECT broadcast_id, state, count() FROM (
        SELECT broadcast_id, contact_id, max({clickhouse.STATE}) AS state
        FROM message_events
        WHERE broadcast_id IN {{ids:Array(UInt64)}}
        GROUP BY broadcast_id, contact_id
    )
    GROUP BY broadcast_id, state
"""

# One row per contact; the error and time come from the row that set its status.
_STATES = f"""
    SELECT contact_id,
           max({clickhouse.STATE}) AS state,
           argMaxIf(message_id, event_ts, message_id IS NOT NULL) AS message_id,
           argMax(tuple(error_code, error), tuple({clickhouse.STATE}, event_ts)) AS failure,
           max(event_ts) AS updated_at
    FROM message_events
    WHERE broadcast_id = {{broadcast:UInt64}} AND contact_id IN {{contacts:Array(UInt64)}}
    GROUP BY contact_id
    FORMAT JSONEachRow
"""

_UNKNOWN = f"""
    SELECT contact_id FROM message_events
    WHERE broadcast_id = {{broadcast:UInt64}}
    GROUP BY contact_id
    HAVING max({clickhouse.STATE}) = 1
    ORDER BY contact_id
    LIMIT {{limit:UInt64}}
"""


def _ids(values) -> str:
    return "[" + ",".join(str(int(v)) for v in values) + "]"


async def counts(broadcast_ids: list[int]) -> dict[int, dict[str, int]]:
    """Contacts per status, per broadcast, keyed like GET /broadcasts/{id}.

    Contacts with no row yet are not included; see with_pending().
    """
    if not broadcast_ids:
        return {}
    rows = await clickhouse.execute(_COUNTS, params={"ids": _ids(broadcast_ids)}, timeout=60)
    result: dict[int, dict[str, int]] = {}
    for line in rows.splitlines():
        broadcast_id, state, count = map(int, line.split("\t"))
        bucket = result.setdefault(broadcast_id, {})
        key = clickhouse.STATES[state]
        bucket[key] = bucket.get(key, 0) + count
    return result


def with_pending(counts_: dict[str, int], total: int) -> dict[str, int]:
    """Count contacts ClickHouse has no row for as PENDING."""
    missing = total - sum(counts_.values())
    if missing > 0:
        counts_ = {**counts_, "PENDING": counts_.get("PENDING", 0) + missing}
    return counts_


async def states(broadcast_id: int, contact_ids: list[int]) -> dict[int, dict]:
    """Each contact's status in a broadcast, for a page of contacts.

    Pages of at most a few thousand: the ids travel in the request URL.
    """
    if not contact_ids:
        return {}
    rows = await clickhouse.execute(
        _STATES, params={"broadcast": broadcast_id, "contacts": _ids(contact_ids)}, timeout=60
    )
    found = {}
    for line in rows.splitlines():
        row = json.loads(line)
        error_code, error = row["failure"]
        found[int(row["contact_id"])] = {
            "status": clickhouse.STATES[row["state"]],
            "message_id": row["message_id"],
            "error_code": error_code,
            "error": error,
            "updated_at": row["updated_at"],
        }
    return found


async def unknown_contacts(broadcast_id: int, limit: int) -> list[int]:
    """Contacts whose strongest row is still UNKNOWN: taken by a worker that
    died and never confirmed by Meta."""
    rows = await clickhouse.execute(_UNKNOWN, params={"broadcast": broadcast_id, "limit": limit}, timeout=60)
    return [int(line) for line in rows.split()]


_CONTACT_IDS = """
    SELECT DISTINCT contact_id FROM message_events
    WHERE broadcast_id = {broadcast:UInt64} AND contact_id > {after:UInt64}
    ORDER BY contact_id
    LIMIT {offset:UInt64}, {limit:UInt64}
"""


async def contact_ids(broadcast_id: int, *, after: int = 0, offset: int = 0, limit: int) -> list[int]:
    """A page of the contacts a broadcast has a row for, in id order: its
    recipients once the upload's audience is gone from Redis."""
    rows = await clickhouse.execute(
        _CONTACT_IDS, params={"broadcast": broadcast_id, "after": after, "offset": offset, "limit": limit}, timeout=60
    )
    return [int(line) for line in rows.split()]

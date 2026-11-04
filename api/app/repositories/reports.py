"""Broadcast reports use each contact's strongest message_events status (clickhouse.STATE)."""

import json
from datetime import datetime, timezone
from uuid import UUID

from app.core import clickhouse

_COUNTS = f"""
    SELECT broadcast_id, state, count() FROM (
        SELECT broadcast_id, contact_id, max({clickhouse.STATE}) AS state
        FROM message_events
        WHERE broadcast_id IN {{ids:Array(String)}}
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
           max(event_ts) AS updated_at,
           min(event_ts) AS sent_at
    FROM message_events
    WHERE broadcast_id = {{broadcast:String}} AND contact_id IN {{contacts:Array(String)}}
    GROUP BY contact_id
    FORMAT JSONEachRow
"""

_UNKNOWN = f"""
    SELECT contact_id FROM message_events
    WHERE broadcast_id = {{broadcast:String}}
    GROUP BY contact_id
    HAVING max({clickhouse.STATE}) = 1
    ORDER BY contact_id
    LIMIT {{limit:UInt64}}
"""

# Contacts whose strongest row is a 131049 failure (Meta's per-person marketing limit), with the
# time of their latest row.
_HELD_BACK = f"""
    SELECT contact_id, max(event_ts) FROM message_events
    WHERE broadcast_id = {{broadcast:String}}
    GROUP BY contact_id
    HAVING max({clickhouse.STATE}) = 8 AND argMax(error_code, tuple({clickhouse.STATE}, event_ts)) = 131049
"""
_LAST_SENT = "SELECT max(event_ts) FROM message_events WHERE broadcast_id = {broadcast:String} AND source = 'api'"


def _ids(values) -> str:
    """A ClickHouse Array(String) parameter of IDs (UUIDs: nothing to escape)."""
    return "[" + ",".join(f"'{UUID(v)}'" for v in values) + "]"


async def counts(broadcast_ids: list[str]) -> dict[str, dict[str, int]]:
    """Counts per broadcast/status, excluding contacts with no event; see with_pending()."""
    if not broadcast_ids:
        return {}
    rows = await clickhouse.execute(_COUNTS, params={"ids": _ids(broadcast_ids)}, timeout=60)
    result: dict[str, dict[str, int]] = {}
    for line in rows.splitlines():
        broadcast_id, state, count = line.split("\t")
        state, count = int(state), int(count)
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


async def states(broadcast_id: str, contact_ids: list[str]) -> dict[str, dict]:
    """Read statuses for a page of contacts; keep pages small because IDs travel in the URL."""
    if not contact_ids:
        return {}
    rows = await clickhouse.execute(
        _STATES, params={"broadcast": broadcast_id, "contacts": _ids(contact_ids)}, timeout=60
    )
    found = {}
    for line in rows.splitlines():
        row = json.loads(line)
        error_code, error = row["failure"]
        found[row["contact_id"]] = {
            "status": clickhouse.STATES[row["state"]],
            "message_id": row["message_id"],
            "error_code": error_code,
            "error": error,
            "updated_at": row["updated_at"],
            "sent_at": row["sent_at"],
        }
    return found


async def unknown_contacts(broadcast_id: str, limit: int) -> list[str]:
    """Contacts whose strongest row is still UNKNOWN: taken by a worker that
    died and never confirmed by Meta."""
    rows = await clickhouse.execute(_UNKNOWN, params={"broadcast": broadcast_id, "limit": limit}, timeout=60)
    return rows.split()


async def held_back(broadcast_id: str) -> dict[str, datetime]:
    """Contacts Meta held back for its marketing limit, and when they failed."""
    rows = await clickhouse.execute(_HELD_BACK, params={"broadcast": broadcast_id}, timeout=60)
    return {contact_id: datetime.fromisoformat(at).replace(tzinfo=timezone.utc)
            for contact_id, at in (line.split("\t") for line in rows.splitlines())}


async def last_sent(broadcast_id: str) -> datetime:
    """When the sender last recorded a row for the broadcast; 1970 if never."""
    at = await clickhouse.execute(_LAST_SENT, params={"broadcast": broadcast_id}, timeout=60)
    return datetime.fromisoformat(at.strip()).replace(tzinfo=timezone.utc)


_CONTACT_IDS = """
    SELECT DISTINCT contact_id FROM message_events
    WHERE broadcast_id = {broadcast:String} AND contact_id > {after:String}
    ORDER BY contact_id
    LIMIT {offset:UInt64}, {limit:UInt64}
"""


_IN_STATE = f"""
    SELECT contact_id FROM message_events
    WHERE broadcast_id = {{broadcast:String}}
    GROUP BY contact_id
    HAVING max({clickhouse.STATE}) = {{state:UInt8}}
    ORDER BY contact_id
    LIMIT {{offset:UInt64}}, {{limit:UInt64}}
"""
_STATE_CODES = {name: code for code, name in clickhouse.STATES.items()}


async def contact_ids_in_state(broadcast_id: str, status: str, *, offset: int = 0, limit: int) -> list[str]:
    """A page of the contacts whose strongest row is `status`, in id order."""
    rows = await clickhouse.execute(
        _IN_STATE,
        params={"broadcast": broadcast_id, "state": _STATE_CODES[status], "offset": offset, "limit": limit},
        timeout=60,
    )
    return rows.split()


async def contact_ids(broadcast_id: str, *, after: str = "", offset: int = 0, limit: int) -> list[str]:
    """A page of the contacts a broadcast has a row for, in id order: its
    recipients once the upload's audience is gone from Redis."""
    rows = await clickhouse.execute(
        _CONTACT_IDS, params={"broadcast": broadcast_id, "after": after, "offset": offset, "limit": limit}, timeout=60
    )
    return rows.split()

"""Broadcast reads served from ClickHouse.

Every event, the sender's and Meta's, is in message_events against its
recipient (see history.py), so a recipient's status is its strongest event
and counts read recipient_state, one row per recipient.
"""

import json

from modules.analytics import clickhouse

_COUNTS = """
    SELECT broadcast_id, state, count()
    FROM recipient_state FINAL
    WHERE owner_id = {owner:UInt64} AND broadcast_id IN {ids:Array(UInt64)}
    GROUP BY broadcast_id, state
"""

# One row per recipient, rebuilt from its events. The error and timestamp
# come from the event that set the final status.
_RECIPIENTS = """
    SELECT recipient_id,
           anyIf(name, name != '') AS name,
           any(phone) AS phone,
           max(multiIf(status_rank > 0, status_rank * 4,
                       status = 'SKIPPED', 2, status = 'UNKNOWN', 1, 0)) AS state,
           argMaxIf(message_id, event_ts, message_id IS NOT NULL) AS message_id,
           argMax(tuple(error_code, error),
                  tuple(multiIf(status_rank > 0, status_rank * 4,
                                status = 'SKIPPED', 2, status = 'UNKNOWN', 1, 0), event_ts)) AS failure,
           max(event_ts) AS updated_at
    FROM message_events
    WHERE owner_id = {owner:UInt64} AND broadcast_id = {broadcast:UInt64} {only}
    GROUP BY recipient_id
    ORDER BY recipient_id
    LIMIT {limit:UInt64} OFFSET {offset:UInt64}
    FORMAT JSONEachRow
"""

_STATE_OF = {name: state for state, name in clickhouse.STATES.items()}


async def counts(owner_id: int, broadcast_ids: list[int]) -> dict[int, dict[str, int]]:
    """Recipient counts per broadcast, keyed like GET /broadcasts/{id}.

    Recipients with no event yet are not included; see with_pending().
    """
    if not broadcast_ids:
        return {}
    rows = await clickhouse.execute(
        _COUNTS, params={"owner": owner_id, "ids": "[" + ",".join(map(str, broadcast_ids)) + "]"}
    )
    result: dict[int, dict[str, int]] = {}
    for line in rows.splitlines():
        broadcast_id, state, count = map(int, line.split("\t"))
        key = clickhouse.STATES[state]
        bucket = result.setdefault(broadcast_id, {})
        bucket[key] = bucket.get(key, 0) + count
    return result


def with_pending(counts_: dict[str, int], total: int) -> dict[str, int]:
    """Count recipients ClickHouse has no event for as PENDING."""
    missing = total - sum(counts_.values())
    if missing > 0:
        counts_ = {**counts_, "PENDING": counts_.get("PENDING", 0) + missing}
    return counts_


async def _rebuild(owner_id: int, broadcast_id: int, *, limit: int, offset: int = 0, only: list[int] | None = None):
    sql = _RECIPIENTS.replace("{only}", "AND recipient_id IN {only:Array(UInt64)}" if only is not None else "")
    params = {"owner": owner_id, "broadcast": broadcast_id, "limit": limit, "offset": offset}
    if only is not None:
        params["only"] = "[" + ",".join(map(str, only)) + "]"
    rows = await clickhouse.execute(sql, params=params, timeout=120)
    out = []
    for line in rows.splitlines():
        row = json.loads(line)
        error_code, error = row.pop("failure")
        out.append({
            "id": int(row["recipient_id"]),
            "broadcast_id": broadcast_id,
            "contact_id": None,  # not kept once the send list is pruned
            "name": row["name"] or None,
            "phone": row["phone"],
            "status": clickhouse.STATES[row.pop("state")],
            "message_id": row["message_id"],
            "error_code": error_code,
            "error": error,
            "updated_at": row["updated_at"],
        })
    return out


async def with_history(owner_id: int, broadcast_id: int, rows: list[dict]) -> list[dict]:
    """Send-list rows (PostgreSQL) with ClickHouse's status applied where stronger.

    The send list only knows what the sender did; delivered, read and later
    failures exist only in ClickHouse. Pages of at most a few thousand rows:
    the ids travel in the request URL.
    """
    if not rows:
        return rows
    found = {
        row["id"]: row
        for row in await _rebuild(owner_id, broadcast_id, limit=len(rows), only=[r["id"] for r in rows])
    }
    out = []
    for row in rows:
        event = found.get(row["id"])
        if event and _STATE_OF[event["status"]] > _STATE_OF.get(row["status"], 0):
            row = {**row, **{k: event[k] for k in ("status", "error_code", "error", "updated_at")}}
        out.append(row)
    return out


async def recipients(owner_id: int, broadcast_id: int, *, limit: int, offset: int = 0) -> list[dict]:
    """Recipients of a broadcast whose send list has been pruned."""
    return await _rebuild(owner_id, broadcast_id, limit=limit, offset=offset)

"""Broadcast reads served from ClickHouse: counts, and recipients once closed out."""

import json

from modules.analytics import clickhouse

_COUNTS = """
    SELECT broadcast_id, state, count()
    FROM recipient_state FINAL
    WHERE owner_id = {owner:UInt64} AND broadcast_id IN {ids:Array(UInt64)}
    GROUP BY broadcast_id, state
"""

# One row per recipient, rebuilt from its events. The error and timestamp
# come from the event that set the final status, as on the PostgreSQL row.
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
    WHERE owner_id = {owner:UInt64} AND broadcast_id = {broadcast:UInt64}
    GROUP BY recipient_id
    ORDER BY recipient_id
    LIMIT {limit:UInt64} OFFSET {offset:UInt64}
    FORMAT JSONEachRow
"""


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


async def recipients(owner_id: int, broadcast_id: int, *, limit: int, offset: int = 0) -> list[dict]:
    rows = await clickhouse.execute(
        _RECIPIENTS,
        params={"owner": owner_id, "broadcast": broadcast_id, "limit": limit, "offset": offset},
        timeout=120,
    )
    out = []
    for line in rows.splitlines():
        row = json.loads(line)
        error_code, error = row.pop("failure")
        out.append({
            "id": int(row["recipient_id"]),
            "broadcast_id": broadcast_id,
            "contact_id": None,  # not kept after close-out
            "name": row["name"] or None,
            "phone": row["phone"],
            "status": clickhouse.STATES[row.pop("state")],
            "message_id": row["message_id"],
            "error_code": error_code,
            "error": error,
            "updated_at": row["updated_at"],
        })
    return out

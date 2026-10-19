"""Rows for ClickHouse's message history, and attaching Meta's statuses to recipients.

A Meta status only carries a wamid. It is stored as received in
message_statuses, then written to message_events against its recipient,
found by wamid in the send list. Both the webhook and the sender do this
after their own write: the webhook after storing the status, the sender after
saving the wamid. Whichever runs second finds the other's row, so a status
that beats the sender to its wamid is attached either way. Doing both is
harmless: identical events collapse. See
docs/Messaging/clickhouse-only-messages.md.
"""

import json

from sqlalchemy import text

from modules.analytics import clickhouse
from modules.analytics.model import RANKS, SENDER_EVENTS
from modules.db.session import engine
from modules.templates.model import utcnow

_RECIPIENTS = text("""
    SELECT r.id AS recipient_id, r.broadcast_id, r.phone, r.name, r.message_id,
           b.owner_id, b.phone_number_id, b.template_name, b.waba_id
    FROM broadcast_recipients r JOIN broadcasts b ON b.id = r.broadcast_id
    WHERE r.message_id = ANY(:wamids)
""")

_STATUSES = """
    SELECT * FROM message_statuses WHERE message_id IN {wamids:Array(String)}
    FORMAT JSONEachRow
"""


def _strings(values) -> str:
    return "[" + ",".join("'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'" for v in values) + "]"


def sender_events(broadcast, recipients) -> list[dict]:
    """message_events rows for what the sender did. PENDING (released, not
    sent) is not an outcome and writes nothing."""
    now = utcnow()
    rows = []
    for recipient in recipients:
        event = SENDER_EVENTS.get(recipient.status)
        if event is None:
            continue
        rows.append({
            "owner_id": broadcast.owner_id, "broadcast_id": broadcast.id, "recipient_id": recipient.id,
            "phone_number_id": broadcast.phone_number_id or "", "template_name": broadcast.template_name,
            "phone": recipient.phone, "name": recipient.name or "", "message_id": recipient.message_id,
            "status": event, "status_rank": RANKS.get(event, 0), "source": "api",
            "event_ts": recipient.updated_at, "received_ts": now,
            "error_code": recipient.error_code, "error": recipient.error, "pricing_category": None,
        })
    return rows


async def attach(statuses: list[dict]) -> list[dict]:
    """message_events rows for the statuses whose recipient the send list knows.

    Only for a broadcast sent from the same WABA as the status. Statuses for
    messages OpenPing didn't send, or whose send list is pruned, get none.
    """
    wamids = sorted({row["message_id"] for row in statuses})
    if not wamids:
        return []
    async with engine.connect() as conn:
        found = {row["message_id"]: row for row in (await conn.execute(_RECIPIENTS, {"wamids": wamids})).mappings()}
    rows = []
    for status in statuses:
        recipient = found.get(status["message_id"])
        if recipient is None or recipient["waba_id"] != status["waba_id"]:
            continue
        rows.append({
            "owner_id": recipient["owner_id"], "broadcast_id": recipient["broadcast_id"],
            "recipient_id": recipient["recipient_id"],
            "phone_number_id": recipient["phone_number_id"] or "", "template_name": recipient["template_name"],
            "phone": recipient["phone"], "name": recipient["name"] or "", "message_id": status["message_id"],
            "status": status["status"], "status_rank": status["status_rank"], "source": "webhook",
            "event_ts": status["event_ts"], "received_ts": status["received_ts"],
            "error_code": status["error_code"], "error": status["error"],
            "pricing_category": status["pricing_category"],
        })
    return rows


async def stored_statuses(wamids: list[str]) -> list[dict]:
    """Meta statuses already in ClickHouse for these wamids."""
    if not wamids:
        return []
    found = await clickhouse.execute(_STATUSES, params={"wamids": _strings(wamids)})
    return [json.loads(line) for line in found.splitlines()]

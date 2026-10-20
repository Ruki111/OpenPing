"""Bounded, scoped ClickHouse reads and immutable content/event writes."""
import json
from modules.analytics import clickhouse

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS inbox_template_usage (
        message_id String, waba_id String, phone_number_id String, contact_id Nullable(UInt64),
        destination String, created_at DateTime64(3, 'UTC')
    ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(created_at) ORDER BY (waba_id, message_id)
    TTL toDateTime(created_at) + INTERVAL 13 MONTH""",
    """CREATE TABLE IF NOT EXISTS inbox_content (
        waba_id String, phone_number_id String, conversation_id String, message_id String,
        created_at DateTime64(3, 'UTC'), payload String
    ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(created_at)
    ORDER BY (waba_id, phone_number_id, conversation_id, message_id)
    TTL toDateTime(created_at) + INTERVAL 13 MONTH""",
    """CREATE TABLE IF NOT EXISTS inbox_events (
        waba_id String, phone_number_id String, conversation_id String, message_id String,
        attempt_id String, event_id String, created_at DateTime64(3, 'UTC'), payload String
    ) ENGINE = ReplacingMergeTree PARTITION BY toYYYYMM(created_at)
    ORDER BY (waba_id, phone_number_id, conversation_id, message_id, attempt_id, event_id)
    TTL toDateTime(created_at) + INTERVAL 13 MONTH""",
    # No receive-time TTL: unresolved receipts must retain their original bytes.
    """CREATE TABLE IF NOT EXISTS webhook_archive (
        receipt_id String, received_at DateTime64(3, 'UTC'), body String
    ) ENGINE = ReplacingMergeTree ORDER BY receipt_id""",
)


async def content(key, payload):
    await clickhouse.insert("inbox_content", [{
        "waba_id": key.waba_id, "phone_number_id": key.phone_number_id,
        "conversation_id": key.conversation_id, "message_id": key.id,
        "created_at": key.created_at, "payload": json.dumps(payload, ensure_ascii=False),
    }])


async def contents(conversation, ids):
    if not ids:
        return {}
    rows = await clickhouse.execute(
        "SELECT message_id, any(payload) AS payload FROM inbox_content "
        "WHERE waba_id = {w:String} AND phone_number_id = {p:String} AND conversation_id = {c:String} "
        "AND message_id IN {ids:Array(String)} AND created_at > now() - INTERVAL 13 MONTH "
        "GROUP BY message_id FORMAT JSONEachRow",
        params={"w": conversation.waba_id, "p": conversation.phone_number_id, "c": conversation.id, "ids": repr(ids)},
    )
    return {r["message_id"]: json.loads(r["payload"]) for r in map(json.loads, rows.splitlines())}


async def archive(receipt_id):
    raw = await clickhouse.execute(
        "SELECT body FROM webhook_archive WHERE receipt_id = {r:String} LIMIT 1 FORMAT JSONEachRow", params={"r": receipt_id})
    return json.loads(raw)["body"] if raw.strip() else None


async def event(key, attempt_id, event_id, payload, *, created_at=None):
    from modules.templates.model import utcnow
    await clickhouse.insert("inbox_events", [{
        "waba_id": key.waba_id, "phone_number_id": key.phone_number_id,
        "conversation_id": key.conversation_id, "message_id": key.id,
        "attempt_id": attempt_id or "", "event_id": event_id,
        "created_at": created_at or utcnow(), "payload": json.dumps(payload, ensure_ascii=False),
    }])


async def previews(waba, number, ids):
    if not ids:
        return {}
    rows = await clickhouse.execute(
        "SELECT message_id, any(payload) AS payload FROM inbox_content "
        "WHERE waba_id = {w:String} AND phone_number_id = {p:String} "
        "AND message_id IN {ids:Array(String)} AND created_at > now() - INTERVAL 13 MONTH "
        "GROUP BY message_id FORMAT JSONEachRow",
        params={"w": waba, "p": number, "ids": repr(ids)})
    return {r["message_id"]: json.loads(r["payload"]).get("text", "")[:200] for r in map(json.loads, rows.splitlines())}

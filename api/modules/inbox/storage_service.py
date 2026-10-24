"""Bounded, scoped ClickHouse reads and immutable content/event writes."""
import json
from modules.analytics import clickhouse_service as clickhouse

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
    # Raw webhooks aren't kept any more.
    "DROP TABLE IF EXISTS webhook_archive",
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


async def event(key, event_id, payload, *, created_at=None):
    from modules.templates.model import utcnow
    await clickhouse.insert("inbox_events", [{
        "waba_id": key.waba_id, "phone_number_id": key.phone_number_id,
        "conversation_id": key.conversation_id, "message_id": key.id,
        # ponytail: attempt_id is unused but in the sort key; dropping it means rebuilding the table.
        "attempt_id": "", "event_id": event_id,
        "created_at": created_at or utcnow(), "payload": json.dumps(payload, ensure_ascii=False),
    }])


async def events(conversation, ids):
    """Each message's strongest status/error event and latest reaction. A reply's state is its
    strongest event's status: QUEUED < IN_FLIGHT < UNKNOWN < ACCEPTED < SENT < FAILED < DELIVERED < READ."""
    if not ids:
        return {}, {}
    rows = await clickhouse.execute(
        "SELECT message_id, argMaxIf(payload, tuple(transform(upper(JSONExtractString(payload, 'status')), "
        "['READ','DELIVERED','FAILED','SENT','ACCEPTED','UNKNOWN','IN_FLIGHT','QUEUED'], [8,7,6,5,4,3,2,1], 0), created_at), "
        "JSONExtractString(payload, 'kind') != 'reaction') AS event_payload, "
        "argMaxIf(payload, created_at, JSONExtractString(payload, 'kind') = 'reaction') AS reaction FROM inbox_events "
        "WHERE waba_id = {w:String} AND phone_number_id = {p:String} AND conversation_id = {c:String} "
        "AND message_id IN {ids:Array(String)} GROUP BY message_id FORMAT JSONEachRow",
        params={"w": conversation.waba_id, "p": conversation.phone_number_id, "c": conversation.id, "ids": repr(ids)})
    rows = list(map(json.loads, rows.splitlines()))
    return ({r["message_id"]: json.loads(r["event_payload"]) if r["event_payload"] else None for r in rows},
            {r["message_id"]: json.loads(r["reaction"]) if r["reaction"] else None for r in rows})


def status(event):
    return str((event or {}).get("status", "")).upper() or None


def reason(event):
    """Why a reply failed, as the thread shows it: a label for known Meta codes, else Meta's own
    words. A failed webhook carries them in errors[]; a refused send under response.error.error."""
    from modules.broadcasts.controller import ERROR_LABELS
    event = event if isinstance(event, dict) else {}
    errors = event.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        error = errors[0]
        data = error.get("error_data")
        text = (data.get("details") if isinstance(data, dict) else None) or error.get("title") or error.get("message")
    else:
        response = event.get("response")
        error = response.get("error") if isinstance(response, dict) else None
        error = error.get("error") if isinstance(error, dict) else None
        error = error if isinstance(error, dict) else {}
        text = event.get("error")
    return ERROR_LABELS.get(error.get("code")) or (text if isinstance(text, str) else None)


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

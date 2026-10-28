"""Bounded, scoped ClickHouse reads and immutable content/event writes."""
import json
from app.core import clickhouse
from app.utils.message_errors import ERROR_LABELS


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


async def resent(repo, conversation, ids):
    """Which of these messages a later reply was sent again from. Content is written before its key
    commits, so a copy counts only once its key exists; a failed stage leaves content behind."""
    if not ids:
        return set()
    rows = await clickhouse.execute(
        "SELECT message_id, JSONExtractString(payload, 'request', 'resend_of') AS original FROM inbox_content "
        "WHERE waba_id = {w:String} AND phone_number_id = {p:String} AND conversation_id = {c:String} "
        "AND original IN {ids:Array(String)} FORMAT JSONEachRow",
        params={"w": conversation.waba_id, "p": conversation.phone_number_id, "c": conversation.id, "ids": repr(ids)})
    copies = {r["message_id"]: r["original"] for r in map(json.loads, rows.splitlines())}
    return {copies[mid] for mid in await repo.existing_keys(list(copies))}


async def event(key, event_id, payload, *, created_at=None):
    from app.models.templates import utcnow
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


def _error(event):
    """Meta's error and its words. A failed webhook carries them in errors[]; a refused send under
    response.error.error."""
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
    return error, text


def reason(event):
    """Why a reply failed, as the thread shows it: a label for known Meta codes, else Meta's own words."""
    error, text = _error(event)
    return ERROR_LABELS.get(error.get("code")) or (text if isinstance(text, str) else None)


# Undeliverable or opted out: the same reply fails again. The window and template approval can
# change, so validate rechecks those on the resend instead.
_FINAL_CODES = {131026, 131050}


def resendable(event):
    """A FAILED reply that could succeed if sent again."""
    return _error(event)[0].get("code") not in _FINAL_CODES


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

"""Replies being sent. Redis holds each one only until Meta answers; the outcome is in ClickHouse.
Requires noeviction and appendonly: a crash loses at most the last second of queued replies."""
from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.uploads.audience import _redis

DAY = 24 * 60 * 60


def _prefix():
    # The database name keeps the tests' replies apart from the app's in a shared Redis.
    return f"{settings.database_url.rsplit('/', 1)[-1]}:inbox"


def _send(mid):
    return f"{_prefix()}:send:{mid}"


def _due(number):
    return f"{_prefix()}:due:{number}"


def _request(actor, request_key):
    return f"{_prefix()}:request:{actor}:{request_key}"


async def request(actor, request_key):
    """(message ID, payload hash) for an Idempotency-Key used in the last day."""
    found = await _redis().hmget(_request(actor, request_key), "message_id", "hash")
    return tuple(found) if found[0] else None


async def reserve(actor, request_key, digest, key):
    """A reply in STAGING. It comes due a minute later, so the send loop finishes it if the request
    dies before queueing it."""
    async with _redis().pipeline(transaction=True) as pipe:
        pipe.hset(_request(actor, request_key), mapping={"message_id": key.id, "hash": digest})
        pipe.expire(_request(actor, request_key), DAY)
        pipe.hset(_send(key.id), mapping={"state": "STAGING", "tries": 0})
        # ponytail: a reply still unsent after a week is dropped; the loop finishes its due entry.
        pipe.expire(_send(key.id), 7 * DAY)
        pipe.zadd(_due(key.phone_number_id), {key.id: utcnow().timestamp() + 60})
        await pipe.execute()


async def get(key):
    """{} once the reply is finished; otherwise its state, attempt, tries and due time."""
    async with _redis().pipeline(transaction=False) as pipe:
        pipe.hgetall(_send(key.id))
        pipe.zscore(_due(key.phone_number_id), key.id)
        found, due = await pipe.execute()
    return {**found, "tries": int(found.get("tries", 0)), "due": due} if found else {}


async def states(ids):
    if not ids:
        return {}
    async with _redis().pipeline(transaction=False) as pipe:
        for mid in ids:
            pipe.hget(_send(mid), "state")
        return {mid: state for mid, state in zip(ids, await pipe.execute()) if state}


async def update(key, **fields):
    await _redis().hset(_send(key.id), mapping=fields)


async def schedule(key, at):
    await _redis().zadd(_due(key.phone_number_id), {key.id: at.timestamp()})


async def finish(key):
    async with _redis().pipeline(transaction=True) as pipe:
        pipe.delete(_send(key.id))
        pipe.zrem(_due(key.phone_number_id), key.id)
        await pipe.execute()


async def due(number, limit):
    """Due message IDs on this number, oldest first."""
    return await _redis().zrangebyscore(_due(number), "-inf", utcnow().timestamp(), start=0, num=limit)


async def numbers():
    """Numbers with replies waiting, due or not."""
    start = len(_due(""))
    return [name[start:] async for name in _redis().scan_iter(match=_due("*"))]

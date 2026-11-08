"""Inbox replies waiting to send, per number, in Redis. Sending moves a reply to "sending" for the
Meta call; it leaves Redis once the outcome is recorded. Only the sender turn's holder sends, so a
reply still in "sending" when a holder starts was interrupted by a crash."""
from redis.exceptions import RedisError  # noqa: F401  callers catch pending.RedisError

from app.core.settings import settings
from app.core.audience import _redis


def _key(number, which):
    # Prefixed with the database name, like upload audiences, so tests never meet the app's keys.
    return f"{settings.database_url.rsplit('/', 1)[-1]}:inbox:{number}:{which}"


async def add(number, message_id):
    await _redis().rpush(_key(number, "waiting"), message_id)


async def take(number):
    """The oldest waiting reply, now marked sending; None when there are none."""
    return await _redis().lmove(_key(number, "waiting"), _key(number, "sending"), "LEFT", "RIGHT")


async def done(number, message_id):
    await _redis().lrem(_key(number, "sending"), 1, message_id)


async def put_back(number, message_id):
    """Return a reply that wasn't sent to the back of the line, so it can't hold up the others."""
    async with _redis().pipeline(transaction=True) as pipe:
        await pipe.lrem(_key(number, "sending"), 1, message_id).rpush(_key(number, "waiting"), message_id).execute()


async def interrupted(number):
    return await _redis().lrange(_key(number, "sending"), 0, -1)


async def waiting(number):
    return await _redis().llen(_key(number, "waiting"))


# Flow messages queued in the thread whose send hasn't reported back, scored by when they were queued.
def _flows():
    return f"{settings.database_url.rsplit('/', 1)[-1]}:inbox:flow-sending"


async def flow_sending(message_id, at):
    await _redis().zadd(_flows(), {message_id: at.timestamp()}, nx=True)


async def flow_done(message_id):
    await _redis().zrem(_flows(), message_id)


async def flows_queued_before(at, limit=100):
    return await _redis().zrangebyscore(_flows(), 0, at.timestamp(), start=0, num=limit)

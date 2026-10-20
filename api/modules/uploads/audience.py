"""Who is in an upload, and what its file said about them: kept in Redis, not
Postgres, until the upload's broadcasts are done.

Two keys per upload:

- `<db>:upload:<id>:contacts`, a sorted set of contact ids (score = id). Sends
  and the recipients page walk it in id order: "the next 500 after
  taken_through" is ZRANGEBYSCORE. A number twice in a file is one member.
- `<db>:upload:<id>:fields`, a hash of contact id -> the row's columns as JSON,
  e.g. {"name": "Asha K", "amount": "450"}. HSETNX: the first row wins.

Writes are idempotent, so an import chunk replayed after a crash changes
nothing. The list never changes once the import is done, so it needs no
transaction with the broadcast's progress, which stays in Postgres.

Redis must run with noeviction and appendonly (docker-compose.yml): this is
the only copy. cleanup() deletes it once no broadcast needs it any more; a
broadcast's results are in ClickHouse by then.
"""

import json

import redis.asyncio as redis
from redis.exceptions import RedisError  # noqa: F401  callers catch audience.RedisError

from modules.environment_variable_settings import settings

_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.from_url(settings.redis_url, decode_responses=True)
    return _client


def _keys(upload_id: int) -> tuple[str, str]:
    # Prefixed with the database name, so the tests' uploads (openping_tests)
    # never collide with the app's in a shared Redis.
    prefix = f"{settings.database_url.rsplit('/', 1)[-1]}:upload:{upload_id}"
    return f"{prefix}:contacts", f"{prefix}:fields"


async def add(upload_id: int, rows: list[tuple[int, dict]]) -> int:
    """Add (contact id, fields) rows in file order; returns the upload's size."""
    contacts, fields = _keys(upload_id)
    async with _redis().pipeline(transaction=True) as pipe:
        for contact_id, values in rows:
            pipe.hsetnx(fields, contact_id, json.dumps(values))
        if rows:
            pipe.zadd(contacts, {contact_id: contact_id for contact_id, _ in rows})
        pipe.zcard(contacts)
        return (await pipe.execute())[-1]


async def exists(upload_id: int) -> bool:
    return bool(await _redis().exists(_keys(upload_id)[0]))


async def page(upload_id: int, *, after: int = 0, offset: int = 0, limit: int) -> list[int]:
    """Contact ids after `after`, in id order."""
    return [int(i) for i in await _redis().zrangebyscore(
        _keys(upload_id)[0], f"({after}", "+inf", start=offset, num=limit)]


async def count_after(upload_id: int, after: int) -> int:
    return await _redis().zcount(_keys(upload_id)[0], f"({after}", "+inf")


async def fields(upload_id: int, ids: list[int]) -> dict[int, dict]:
    """Each contact's columns from the file; {} for any not in the upload."""
    if not ids:
        return {}
    values = await _redis().hmget(_keys(upload_id)[1], ids)
    return {i: json.loads(v) if v else {} for i, v in zip(ids, values)}


async def members(upload_id: int, ids: list[int]) -> list[int]:
    """Which of `ids` are in the upload."""
    if not ids:
        return []
    scores = await _redis().zmscore(_keys(upload_id)[0], ids)
    return [i for i, score in zip(ids, scores) if score is not None]


async def drop(upload_id: int) -> None:
    await _redis().delete(*_keys(upload_id))


if __name__ == "__main__":
    # Self-check against a running Redis: python -m modules.uploads.audience
    import asyncio

    async def check():
        upload = 999_999_999
        await drop(upload)
        assert await add(upload, [(30, {"name": "C"}), (10, {"name": "A"}), (10, {"name": "A again"})]) == 2
        assert await add(upload, [(20, {"name": "B"}), (10, {"name": "A later"})]) == 3  # replay-safe
        assert await page(upload, limit=10) == [10, 20, 30]
        assert await page(upload, after=10, limit=1) == [20]
        assert await page(upload, offset=2, limit=5) == [30]
        assert await count_after(upload, 10) == 2
        assert await fields(upload, [10, 99]) == {10: {"name": "A"}, 99: {}}  # first row wins
        assert await members(upload, [20, 99]) == [20]
        await drop(upload)
        assert not await exists(upload)
        print("audience: all checks passed")

    asyncio.run(check())

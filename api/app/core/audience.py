"""Redis audiences: contact IDs in ID order (one score, so Redis sorts them as strings) and
first-row-wins fields, immutable after import.
Requires noeviction and appendonly: this is the only copy until broadcasts finish."""

import json

import redis.asyncio as redis
from redis.exceptions import RedisError  # noqa: F401  callers catch audience.RedisError

from app.core.settings import settings

_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.from_url(settings.redis_url, decode_responses=True)
    return _client


def _keys(upload_id: str) -> tuple[str, str]:
    # Prefixed with the database name, so the tests' uploads (openping_tests)
    # never collide with the app's in a shared Redis.
    prefix = f"{settings.database_url.rsplit('/', 1)[-1]}:upload:{upload_id}"
    return f"{prefix}:contacts", f"{prefix}:fields"


async def add(upload_id: str, rows: list[tuple[str, dict]]) -> int:
    """Add (contact id, fields) rows in file order; returns the upload's size."""
    contacts, fields = _keys(upload_id)
    async with _redis().pipeline(transaction=True) as pipe:
        for contact_id, values in rows:
            pipe.hsetnx(fields, contact_id, json.dumps(values))
        if rows:
            pipe.zadd(contacts, {contact_id: 0 for contact_id, _ in rows})
        pipe.zcard(contacts)
        return (await pipe.execute())[-1]


async def exists(upload_id: str) -> bool:
    return bool(await _redis().exists(_keys(upload_id)[0]))


def _after(after: str) -> str:
    return f"({after}" if after else "-"


async def page(upload_id: str, *, after: str = "", offset: int = 0, limit: int) -> list[str]:
    """Contact ids after `after` ("": from the start), in id order."""
    return await _redis().zrangebylex(_keys(upload_id)[0], _after(after), "+", start=offset, num=limit)


async def count_after(upload_id: str, after: str) -> int:
    return await _redis().zlexcount(_keys(upload_id)[0], _after(after), "+")


async def fields(upload_id: str, ids: list[str]) -> dict[str, dict]:
    """Each contact's columns from the file; {} for any not in the upload."""
    if not ids:
        return {}
    values = await _redis().hmget(_keys(upload_id)[1], ids)
    return {i: json.loads(v) if v else {} for i, v in zip(ids, values)}


async def members(upload_id: str, ids: list[str]) -> list[str]:
    """Which of `ids` are in the upload."""
    if not ids:
        return []
    scores = await _redis().zmscore(_keys(upload_id)[0], ids)
    return [i for i, score in zip(ids, scores) if score is not None]


async def drop(upload_id: str) -> None:
    await _redis().delete(*_keys(upload_id))


if __name__ == "__main__":
    # Self-check against a running Redis: python -m app.core.audience
    import asyncio

    async def check():
        from app.models.ids import new_id

        upload = new_id()
        a, b, c, missing = sorted(new_id() for _ in range(4))
        await drop(upload)
        assert await add(upload, [(c, {"name": "C"}), (a, {"name": "A"}), (a, {"name": "A again"})]) == 2
        assert await add(upload, [(b, {"name": "B"}), (a, {"name": "A later"})]) == 3  # replay-safe
        assert await page(upload, limit=10) == [a, b, c]
        assert await page(upload, after=a, limit=1) == [b]
        assert await page(upload, offset=2, limit=5) == [c]
        assert await count_after(upload, a) == 2 and await count_after(upload, "") == 3
        assert await fields(upload, [a, missing]) == {a: {"name": "A"}, missing: {}}  # first row wins
        assert await members(upload, [b, missing]) == [b]
        await drop(upload)
        assert not await exists(upload)
        print("audience: all checks passed")

    asyncio.run(check())

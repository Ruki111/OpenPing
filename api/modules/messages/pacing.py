"""Pace against Meta's per-number throughput: STANDARD 80/s, coexistence/unknown response 20/s.
Unknown levels stay at STANDARD; see docs/broadcast.md."""

import asyncio
import logging
import math
import time
from dataclasses import dataclass

from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)

STANDARD = 80
BUSINESS_APP = 20
UNKNOWN = 20
# Throughput counts incoming messages too, so leave room for replies.
HEADROOM = 0.9
# A send takes about this long to answer; sends at once = rate × this.
LATENCY = 0.25
MAX_CONCURRENCY = 256
# How long a number's limits are trusted before asking Meta again.
CACHE_SECONDS = 600
# A failed ask (an expired token, a Meta blip) is retried sooner, so a reconnect takes effect.
FAILURE_CACHE_SECONDS = 60

_limits: dict[str, tuple[float, dict | None]] = {}  # number -> (expires at, Meta's answer)
_limiters: dict[str, "RateLimiter"] = {}


class RateLimiter:
    """Evenly spaced sends, in memory. Only the process holding a number's sender turn sends
    from it, so the next slot needn't be shared."""

    def __init__(self, rate: float) -> None:
        self.rate = rate
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait = self._next - now
            self._next = max(now, self._next) + 1 / self.rate
        if wait > 0:
            await asyncio.sleep(wait)


@dataclass
class Pace:
    limits: dict | None  # Meta's answer, None if it couldn't be asked
    rate: float  # messages per second this broadcast sends at
    concurrency: int  # sends in flight at once
    limiter: RateLimiter


async def meta_limits(phone_number_id: str) -> dict | None:
    """Meta's answer for the number (see whatsapp.get_sending_limits),
    cached; None if Meta couldn't be asked."""
    cached = _limits.get(phone_number_id)
    if cached and time.monotonic() < cached[0]:
        return cached[1]
    try:
        limits = await whatsapp.get_sending_limits(phone_number_id)
    except Exception as error:
        logger.warning("Could not read Meta's limits for number %s: %s", phone_number_id, error)
        limits = None
    _limits[phone_number_id] = (time.monotonic() + (CACHE_SECONDS if limits else FAILURE_CACHE_SECONDS), limits)
    return limits


def forget(phone_number_id: str) -> None:
    """Ask Meta again next time: after a rate limit the level may have changed."""
    _limits.pop(phone_number_id, None)


def throughput(limits: dict | None) -> int:
    """Meta's messages per second for a number, from what is documented."""
    if limits is None:
        return UNKNOWN
    if limits.get("is_on_biz_app"):
        return BUSINESS_APP
    level = limits.get("throughput")
    if level not in (None, "STANDARD"):
        # Probably the 1,000 a second upgrade, but Meta doesn't document its
        # name: stay at the documented default until it's confirmed.
        logger.warning("Unrecognised throughput level %r: pacing at the documented default", level)
    return STANDARD


def choose(limits: dict | None, configured_rate: float, configured_concurrency: int) -> tuple[float, int]:
    """(rate, concurrency) for a number, within the settings."""
    meta = throughput(limits) * HEADROOM
    rate = min(meta, configured_rate) if configured_rate > 0 else meta
    concurrency = min(MAX_CONCURRENCY, max(1, math.ceil(rate * LATENCY)))
    if configured_concurrency > 0:
        concurrency = min(concurrency, configured_concurrency)
    return rate, concurrency


async def pace(phone_number_id: str) -> Pace:
    """Check Meta's limit for the number, then pick the rate and concurrency."""
    limits = await meta_limits(phone_number_id)
    rate, concurrency = choose(limits, settings.broadcast_rate_limit, settings.broadcast_concurrency)
    limiter = _limiters.get(phone_number_id)
    if limiter is None or limiter.rate != rate:
        limiter = _limiters[phone_number_id] = RateLimiter(rate)
    return Pace(limits=limits, rate=rate, concurrency=concurrency, limiter=limiter)


if __name__ == "__main__":
    standard = {"throughput": "STANDARD", "is_on_biz_app": False}
    assert choose(standard, 0, 0) == (72.0, 18)
    assert choose({"throughput": "STANDARD", "is_on_biz_app": True}, 0, 0) == (18.0, 5)
    assert choose({"throughput": "SOMETHING_NEW"}, 0, 0) == (72.0, 18)  # never faster than documented
    assert choose(None, 0, 0) == (18.0, 5)
    assert choose(standard, 50, 0) == (50, 13)  # the setting lowers it
    assert choose(standard, 500, 0) == (72.0, 18)  # but never above Meta's
    assert choose(standard, 0, 10) == (72.0, 10)  # concurrency cap

    async def spacing():
        limiter = RateLimiter(100)
        start = time.monotonic()
        await asyncio.gather(*(limiter.acquire() for _ in range(51)))
        elapsed = time.monotonic() - start
        assert 0.45 < elapsed < 0.7, elapsed  # 50 gaps of 10 ms

    asyncio.run(spacing())

    async def failure_is_retried_sooner():
        from unittest.mock import AsyncMock, patch
        _limits.clear()
        with patch.object(whatsapp, "get_sending_limits", AsyncMock(side_effect=RuntimeError("expired token"))):
            assert await meta_limits("n") is None
        assert _limits["n"][0] - time.monotonic() <= FAILURE_CACHE_SECONDS
        _limits["n"] = (time.monotonic() - 1, None)  # the failure window has passed
        with patch.object(whatsapp, "get_sending_limits", AsyncMock(return_value=standard)):
            assert await meta_limits("n") == standard  # asked again, and the answer kept long
        assert _limits["n"][0] - time.monotonic() > FAILURE_CACHE_SECONDS

    asyncio.run(failure_is_retried_sooner())
    print("pacing: all checks passed")

"""How fast a broadcast sends: Meta's limit for the number, checked before
sending, and a rate limiter that keeps under it.

Meta allows each business phone number a throughput (messages per second,
incoming and outgoing together): 80 by default, 1,000 once Meta upgrades the
number, 20 for a number also used in the WhatsApp Business app. The level is
read from the Graph API (`{phone-number-id}?fields=throughput`) at the start
of every run, cached for a few minutes, and the send rate is that minus some
room for incoming messages, or BROADCAST_RATE_LIMIT if lower. How many sends
run at once follows from the rate: enough to keep it busy while each call
waits for Meta's answer. See docs/broadcast.md, "Speed and limits".
"""

import asyncio
import logging
import math
import time
from dataclasses import dataclass

from modules.environment_variable_settings import settings
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)

# Meta's throughput levels, in messages per second. STANDARD is documented as
# 80; HIGH is the 1,000 a/s upgrade. Anything else, or no answer at all, is
# treated as the lowest documented level, 20 (numbers shared with the
# WhatsApp Business app): too slow is safe, too fast earns 130429s.
LEVELS = {"STANDARD": 80, "HIGH": 1000}
UNKNOWN_LEVEL = 20
# Throughput counts incoming messages too, so leave room for replies.
HEADROOM = 0.9
# A send takes about this long to answer; sends at once = rate × this.
LATENCY = 0.25
MAX_CONCURRENCY = 256
# How long a number's level is trusted before asking Meta again.
CACHE_SECONDS = 600

_levels: dict[str, tuple[float, str | None]] = {}
_limiters: dict[str, "RateLimiter"] = {}


class RateLimiter:
    """At most `rate` acquisitions per second, evenly spaced.

    ponytail: per process and per number. Only one broadcast sends per
    number at a time across all processes (the lease and the per-number
    queue), so that's enough; a shared limiter (Redis) would be needed only
    if two processes ever sent for one number at once.
    """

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
    level: str | None  # what Meta said, None if it couldn't be asked
    rate: float  # messages per second this broadcast sends at
    concurrency: int  # sends in flight at once
    limiter: RateLimiter


async def meta_level(phone_number_id: str) -> str | None:
    """The number's throughput level from Meta, cached; None if unknown."""
    cached = _levels.get(phone_number_id)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        level = await whatsapp.get_throughput_level(phone_number_id)
    except Exception as error:
        logger.warning("Could not read Meta's throughput for number %s: %s", phone_number_id, error)
        level = None
    _levels[phone_number_id] = (time.monotonic(), level)
    return level


def forget(phone_number_id: str) -> None:
    """Ask Meta again next time: after a rate limit the level may have changed."""
    _levels.pop(phone_number_id, None)


def choose(level: str | None, configured_rate: float, configured_concurrency: int) -> tuple[float, int]:
    """(rate, concurrency) for a number at `level`, within the settings."""
    meta = LEVELS.get(level or "", UNKNOWN_LEVEL) * HEADROOM
    rate = min(meta, configured_rate) if configured_rate > 0 else meta
    concurrency = min(MAX_CONCURRENCY, max(1, math.ceil(rate * LATENCY)))
    if configured_concurrency > 0:
        concurrency = min(concurrency, configured_concurrency)
    return rate, concurrency


async def pace(phone_number_id: str) -> Pace:
    """Check Meta's limit for the number, then pick the rate and concurrency."""
    level = await meta_level(phone_number_id)
    rate, concurrency = choose(level, settings.broadcast_rate_limit, settings.broadcast_concurrency)
    limiter = _limiters.get(phone_number_id)
    if limiter is None or limiter.rate != rate:
        limiter = _limiters[phone_number_id] = RateLimiter(rate)
    return Pace(level=level, rate=rate, concurrency=concurrency, limiter=limiter)


if __name__ == "__main__":
    # Self-check: python -m modules.broadcasts.pacing
    assert choose("STANDARD", 0, 0) == (72.0, 18)
    assert choose("HIGH", 0, 0) == (900.0, 225)
    assert choose(None, 0, 0) == (18.0, 5)
    assert choose("SOMETHING_NEW", 0, 0) == (18.0, 5)
    assert choose("HIGH", 50, 0) == (50, 13)  # the setting caps Meta's limit
    assert choose("STANDARD", 500, 0) == (72.0, 18)  # never above Meta's
    assert choose("HIGH", 0, 10) == (900.0, 10)  # concurrency cap

    async def spacing():
        limiter = RateLimiter(100)
        start = time.monotonic()
        await asyncio.gather(*(limiter.acquire() for _ in range(51)))
        elapsed = time.monotonic() - start
        assert 0.45 < elapsed < 0.7, elapsed  # 50 gaps of 10 ms

    asyncio.run(spacing())
    print("pacing: all checks passed")

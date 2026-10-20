"""How fast a broadcast sends: Meta's limit for the number, checked before
sending, and a rate limiter that keeps under it.

Meta allows each business phone number a throughput, in messages per second,
incoming and outgoing together. What is documented, and what this relies on
(https://developers.facebook.com/documentation/business-messaging/whatsapp/throughput,
checked 20 October 2026, and the connected number's own answer):

- `throughput.level` "STANDARD" is the default, 80 messages a second.
- A number also used in the WhatsApp Business app (`is_on_biz_app`) is fixed
  at 20 a second.
- Meta upgrades busy numbers to 1,000 a second, but doesn't document the level
  name that reports it. Any level other than STANDARD is therefore paced as
  STANDARD, never faster, and logged, so it can be added once it's known.
- No answer at all: 20 a second, the lowest documented throughput.

The number's limits are read from the Graph API in one call
(`{phone-number-id}?fields=throughput,is_on_biz_app,
whatsapp_business_manager_messaging_limit`) at the start of every run, and
kept for a few minutes. The daily messaging limit in the same answer is used
by allowance.py. See docs/broadcast.md, "How fast it sends".
"""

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

_limits: dict[str, tuple[float, dict | None]] = {}
_limiters: dict[str, "RateLimiter"] = {}


class RateLimiter:
    """Evenly spaced acquisitions; numbered senders share a PostgreSQL budget.

    A number-less instance is a local limiter for standalone callers/tests.
    """

    def __init__(self, rate: float, number: str | None = None) -> None:
        self.rate = rate
        self.number = number
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        if self.number:
            from modules.inbox.coordinator import acquire
            await acquire(self.number, self.rate)
            return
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
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        limits = await whatsapp.get_sending_limits(phone_number_id)
    except Exception as error:
        logger.warning("Could not read Meta's limits for number %s: %s", phone_number_id, error)
        limits = None
    _limits[phone_number_id] = (time.monotonic(), limits)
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
        limiter = _limiters[phone_number_id] = RateLimiter(rate, phone_number_id)
    return Pace(limits=limits, rate=rate, concurrency=concurrency, limiter=limiter)


if __name__ == "__main__":
    # Self-check: python -m modules.broadcasts.pacing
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
    print("pacing: all checks passed")

"""Check Meta's rolling 24-hour unique-recipient limit using accepted OpenPing events. Overlaps
may overcount; sends outside OpenPing are unseen."""

import logging
import re
from dataclasses import dataclass

import httpx

from modules.environment_variable_settings import settings
from modules.analytics import clickhouse
from modules.broadcasts import pacing

logger = logging.getLogger(__name__)

_TIER = re.compile(r"TIER_(\d+)(K?)")

_USED = """
    SELECT uniqExact(identity) FROM (
        SELECT concat('contact:', toString(contact_id)) AS identity FROM message_events
        WHERE status = 'ACCEPTED' AND broadcast_id != 0 AND received_ts > now64(3) - INTERVAL 24 HOUR
        UNION ALL
        SELECT if(isNotNull(contact_id), concat('contact:', toString(assumeNotNull(contact_id))), concat('phone:', destination)) AS identity
        FROM inbox_template_usage WHERE waba_id = {waba:String} AND created_at > now64(3) - INTERVAL 24 HOUR
    )
"""


def daily_limit(value) -> tuple[bool, int | None]:
    """(known, limit) from Meta's value; limit None means unlimited."""
    if value == "TIER_UNLIMITED":
        return True, None
    match = _TIER.fullmatch(str(value or ""))
    if not match:
        return False, None
    return True, int(match[1]) * (1000 if match[2] else 1)


@dataclass
class Allowance:
    # wait: fits the daily limit but not today's remaining allowance; over: exceeds the full limit.
    # unknown: Meta unavailable.
    status: str
    needed: int
    limit: int | None = None
    used: int = 0

    @property
    def available(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.used)

    @property
    def message(self) -> str:
        if self.status == "over":
            return (
                f"This broadcast needs {self.needed:,} people, but Meta allows this WhatsApp account "
                f"{self.limit:,} different people per 24 hours. Split it into smaller uploads, "
                "or wait until Meta raises the limit."
            )
        if self.status == "wait":
            return (
                f"Meta allows {self.limit:,} different people per 24 hours; OpenPing messaged {self.used:,} "
                f"in the last 24 hours, so {self.available:,} are left and this broadcast needs {self.needed:,}."
            )
        if self.status == "unknown":
            return "Meta's daily messaging limit couldn't be checked."
        return ""


async def used_last_24h() -> int:
    return int((await clickhouse.execute(_USED, timeout=60, params={"waba": settings.meta_waba_id})).strip() or 0)


async def check(phone_number_id: str, needed: int) -> Allowance:
    """Whether `needed` more people fit Meta's daily limit right now."""
    limits = await pacing.meta_limits(phone_number_id)
    known, limit = daily_limit((limits or {}).get("messaging_limit"))
    if not known:
        if limits is not None:
            logger.warning("Unrecognised messaging limit %r", limits.get("messaging_limit"))
        return Allowance("unknown", needed)
    if limit is None:
        return Allowance("unlimited", needed)
    if needed > limit:
        return Allowance("over", needed, limit)
    try:
        used = await used_last_24h()
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("Could not count today's recipients: %s", error)
        return Allowance("unknown", needed, limit)
    return Allowance("ok" if needed <= limit - used else "wait", needed, limit, used)


if __name__ == "__main__":
    # Self-check: python -m modules.broadcasts.allowance
    assert daily_limit("TIER_250") == (True, 250)
    assert daily_limit("TIER_2K") == (True, 2000)
    assert daily_limit("TIER_100K") == (True, 100_000)
    assert daily_limit("TIER_UNLIMITED") == (True, None)
    assert daily_limit(None) == (False, None)
    assert daily_limit("SOMETHING") == (False, None)
    assert Allowance("wait", 1500, 2000, 900).available == 1100
    assert "Split it" in Allowance("over", 6_000_000, 2000).message
    print("allowance: all checks passed")

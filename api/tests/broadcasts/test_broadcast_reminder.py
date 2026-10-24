"""Who a reminder broadcast skips. Run: python -m tests.broadcasts.test_broadcast_reminder."""

from datetime import datetime, timezone

from modules.broadcasts.sender_service import reminder_skip

SENT = {"status": "DELIVERED", "sent_at": "2026-10-22 10:00:00.000"}
BEFORE = datetime(2026, 10, 22, 9, 0, tzinfo=timezone.utc)
AFTER = datetime(2026, 10, 22, 11, 0, tzinfo=timezone.utc)

assert reminder_skip(SENT, None) is None, "got it, never wrote: remind"
assert reminder_skip(SENT, BEFORE) is None, "last wrote before the first message: remind"
assert "replied" in reminder_skip(SENT, AFTER), "replied after the first message: skip"
assert "didn't reach" in reminder_skip(None, None), "no record of the first message: skip"
for status in ("FAILED", "SKIPPED", "IN_FLIGHT"):
    assert "didn't reach" in reminder_skip({**SENT, "status": status}, None), status

print("All broadcast reminder checks passed.")

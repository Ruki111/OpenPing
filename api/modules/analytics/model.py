# What the sender's own outcomes are called in message_events. IN_FLIGHT
# after a send means Meta may or may not have it: UNKNOWN, so dashboard
# counts show it as the UI always has. PENDING is not an outcome.
SENDER_EVENTS = {"SENT": "ACCEPTED", "FAILED": "FAILED", "SKIPPED": "SKIPPED", "IN_FLIGHT": "UNKNOWN"}
# Meta statuses kept in ClickHouse's message_statuses, `played` included.
WEBHOOK_EVENTS = {"sent": "SENT", "delivered": "DELIVERED", "read": "READ", "played": "PLAYED", "failed": "FAILED"}
# status_rank: SENT < FAILED < DELIVERED < READ. Delivery beats a reordered
# failure, and a failure beats a late `sent`. Anything else is 0.
RANKS = {"ACCEPTED": 1, "SENT": 1, "FAILED": 2, "DELIVERED": 3, "READ": 4, "PLAYED": 4}

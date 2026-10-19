# Meta statuses written to message_events, `played` included.
WEBHOOK_EVENTS = {"sent": "SENT", "delivered": "DELIVERED", "read": "READ", "played": "PLAYED", "failed": "FAILED"}
# status_rank: SENT < FAILED < DELIVERED < READ. Delivery beats a reordered
# failure, and a failure beats a late `sent`. The sender's ACCEPTED is Meta's
# answer to the send call, the same strength as a `sent` webhook. Anything
# else (SKIPPED, UNKNOWN) is 0.
RANKS = {"ACCEPTED": 1, "SENT": 1, "FAILED": 2, "DELIVERED": 3, "READ": 4, "PLAYED": 4}

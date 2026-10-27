# Meta statuses written to message_events, `played` included.
WEBHOOK_EVENTS = {"sent": "SENT", "delivered": "DELIVERED", "read": "READ", "played": "PLAYED", "failed": "FAILED"}
# SENT/ACCEPTED < FAILED < DELIVERED < READ; other statuses rank 0. Confirmed delivery outranks
# reordered failures.
RANKS = {"ACCEPTED": 1, "SENT": 1, "FAILED": 2, "DELIVERED": 3, "READ": 4, "PLAYED": 4}

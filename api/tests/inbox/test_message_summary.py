"""How each inbound WhatsApp type reads in the conversation list. Offline."""

from app.services.inbox import summary

assert summary({"type": "contacts", "contacts": [{"name": {"formatted_name": "Anup"}}]}) == "Contact: Anup"
assert summary({"type": "contacts", "contacts": []}) == "Contact card"
assert summary({"type": "contacts", "contacts": [{"name": None}]}) == "Contact card"
assert summary({"type": "contacts", "contacts": [{"name": "not a dict"}]}) == "Contact card"
assert summary({"type": "unsupported", "unsupported": {"type": "poll_creation"}}) == "Poll (can't be shown here)"
assert summary({"type": "unsupported", "unsupported": {"type": "poll_update"}}) == "Poll vote (can't be shown here)"
# Older API versions send only the error, with no inner type.
assert summary({"type": "unsupported", "errors": [{"code": 131051}]}) == "Message (can't be shown here)"
assert summary({"type": "document", "document": {"filename": "a.doc"}}) == "a.doc"
print("all checks passed")

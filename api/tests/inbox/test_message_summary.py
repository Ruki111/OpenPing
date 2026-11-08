"""How each inbound WhatsApp type reads in the conversation list. Offline."""

from app.services.inbox import sent_snapshot, summary

assert summary({"type": "contacts", "contacts": [{"name": {"formatted_name": "Anup"}}]}) == "Contact: Anup"
assert summary({"type": "contacts", "contacts": []}) == "Contact card"
assert summary({"type": "contacts", "contacts": [{"name": None}]}) == "Contact card"
assert summary({"type": "contacts", "contacts": [{"name": "not a dict"}]}) == "Contact card"
assert summary({"type": "unsupported", "unsupported": {"type": "poll_creation"}}) == "Poll (can't be shown here)"
assert summary({"type": "unsupported", "unsupported": {"type": "poll_update"}}) == "Poll vote (can't be shown here)"
# Older API versions send only the error, with no inner type.
assert summary({"type": "unsupported", "errors": [{"code": 131051}]}) == "Message (can't be shown here)"
assert summary({"type": "document", "document": {"filename": "a.doc"}}) == "a.doc"

# Sent messages keep the parts WhatsApp shows around the body.
hello = {"header": {"format": "TEXT", "text": "Hello {{1}}"}, "body": {"text": "Hi {{1}}"},
         "footer": {"text": "Sample"}, "buttons": [{"type": "QUICK_REPLY", "text": "Yes"}]}
sent = sent_snapshot("template", {"name": "hello", "components": [
    {"type": "header", "parameters": [{"type": "text", "text": "World"}]},
    {"type": "body", "parameters": [{"type": "text", "text": "Anup"}]}]}, hello)
assert (sent["text"], sent["parts"]) == ("Hi Anup", {"header": "Hello World", "footer": "Sample", "buttons": ["Yes"]})
assert sent_snapshot("template", {"name": "gone"})["text"] == "gone"
buttons = sent_snapshot("interactive", {"type": "button", "body": {"text": "Hi Sir"},
                                        "action": {"buttons": [{"type": "reply", "reply": {"id": "y", "title": "Yes"}},
                                                               {"type": "reply", "reply": {"id": "n", "title": "No"}}]}})
assert (buttons["text"], buttons["parts"]["buttons"]) == ("Hi Sir", ["Yes", "No"])
assert sent_snapshot("interactive", {"type": "list", "body": {"text": "Pick"}, "action": {"button": "Menu"}})["parts"]["buttons"] == ["Menu"]
assert sent_snapshot("text", {"body": "plain"})["text"] == "plain"
assert sent_snapshot("image", {"link": "https://x/y.png"})["text"] == ""
print("all checks passed")

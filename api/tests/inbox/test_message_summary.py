"""How each inbound WhatsApp type reads in the conversation list. Offline."""

from app.services.inbox import sent_media, sent_snapshot, summary

assert summary({"type": "contacts", "contacts": [{"name": {"formatted_name": "Anup"}}]}) == "Contact: Anup"
assert summary({"type": "contacts", "contacts": []}) == "Contact card"
assert summary({"type": "contacts", "contacts": [{"name": None}]}) == "Contact card"
assert summary({"type": "contacts", "contacts": [{"name": "not a dict"}]}) == "Contact card"
assert summary({"type": "unsupported", "unsupported": {"type": "poll_creation"}}) == "Poll (can't be shown here)"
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
named = sent_snapshot("template", {"name": "n", "components": [{"type": "body", "parameters": [
    {"type": "text", "text": "A-1", "parameter_name": "order"}, {"type": "text", "text": "Anup", "parameter_name": "name"}]}]},
    {"body": {"text": "Hi {{name}}, order {{order}}"}})
assert named["text"] == "Hi Anup, order A-1"
place = sent_snapshot("location", {"latitude": "20.5", "longitude": "82.6", "name": "Shop"})
assert place["raw"]["location"] == {"latitude": 20.5, "longitude": 82.6, "name": "Shop"} and place["text"] == "Shop"
assert sent_snapshot("image", {"link": "https://x/y.png"})["text"] == ""
# A file sent by Meta media ID is fetched back for the thread, wherever the message carries it.
assert sent_media("image", {"id": "7", "caption": "c"}) == ("image", {"id": "7", "caption": "c"})
assert sent_media("image", {"link": "https://x/y.png"}) == (None, None)
assert sent_media("template", {"components": [{"type": "header", "parameters": [{"type": "image", "image": {"id": "8"}}]}]}) == ("image", {"id": "8"})
assert sent_media("template", {"components": [{"type": "body", "parameters": []}]}) == (None, None)
assert sent_media("interactive", {"header": {"type": "document", "document": {"id": "9", "filename": "a.pdf"}}}) == ("document", {"id": "9", "filename": "a.pdf"})
assert sent_media("interactive", {"header": {"type": "text", "text": "Hi"}}) == (None, None)
assert sent_media("text", {"body": "x"}) == (None, None)
print("all checks passed")

"""Offline: the reason a failed inbox reply shows. uv run python -m tests.inbox.test_failure_reason"""
from app.repositories.inbox_storage import reason, resendable


def run():
    # A failed status webhook: known code gets the label, not Meta's terse details.
    webhook = {"id": "wamid.X", "status": "failed", "errors": [{"code": 131026, "title": "Message undeliverable",
               "error_data": {"details": "Message Undeliverable."}}]}
    assert reason(webhook) == "Not deliverable — the number may not be on WhatsApp"
    # Unknown code: Meta's details, then title.
    assert reason({"status": "failed", "errors": [{"code": 1, "error_data": {"details": "Boom"}}]}) == "Boom"
    assert reason({"status": "failed", "errors": [{"code": 1, "title": "Title only"}]}) == "Title only"
    # A refused send: the code sits under response.error.error.
    refused = {"status": "FAILED", "error": "(#131047) Re-engagement message",
               "response": {"error": {"error": {"code": 131047, "message": "Re-engagement message"}}, "http_status": 400}}
    assert reason(refused) == "More than 24 hours since this person last messaged you"
    refused["response"]["error"]["error"]["code"] = 999999
    assert reason(refused) == "(#131047) Re-engagement message"
    # Local failures and non-Meta exceptions keep their own text; nothing usable gives None.
    assert reason({"status": "FAILED", "error": "The reply's content is unavailable"}) == "The reply's content is unavailable"
    assert reason({"status": "UNKNOWN", "response": {"error": "ReadTimeout"}}) is None
    assert reason(None) is None
    # Send again: undeliverable and opted out never; the window and templates are validate's to recheck.
    assert resendable({"status": "failed", "errors": [{"code": 130429}]})
    assert resendable({"status": "FAILED", "error": "The reply could not be queued. Send it again."})
    assert not resendable(webhook) and not resendable({"status": "failed", "errors": [{"code": 131050}]})
    assert resendable(refused | {"response": {"error": {"error": {"code": 131047}}}})
    assert resendable({"status": "failed", "errors": [{"code": 132015}]})
    print("ok")


if __name__ == "__main__":
    run()

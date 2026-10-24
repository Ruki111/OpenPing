"""Template webhook WABA scoping and live events. No database or provider calls. Run:
python -m tests.webhooks.test_template_webhooks."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

from modules.inbox.realtime_service import InboxNotifications, templates_channel
from modules.webhooks import controller

REMOTE = {"id": "900", "name": "made_in_manager", "language": "en_US", "category": "UTILITY",
          "status": "APPROVED", "components": [{"type": "BODY", "text": "Hi"}]}


def fake_session(found=None):
    session = MagicMock()
    session.exec = AsyncMock(return_value=MagicMock(first=MagicMock(return_value=found)))
    session.execute = AsyncMock()
    return session


def notified(session) -> dict:
    return json.loads(session.execute.await_args.args[1]["payload"])


async def run():
    event = {"message_template_id": 900, "event": "APPROVED"}

    session = fake_session()
    with patch.object(controller, "_fetch_template", AsyncMock(return_value=REMOTE)) as fetch:
        result = await controller._handle_change(session, "message_template_status_update", event, [5], "waba-a")
    assert "waba_id" in str(session.exec.await_args.args[0]), "template lookup must filter by WABA"
    fetch.assert_awaited_once_with("900")
    imported = session.add.call_args.args[0]
    assert (imported.waba_id, imported.name, imported.meta_template_id) == ("waba-a", "made_in_manager", "900")
    assert result["name"] == "made_in_manager"
    assert notified(session)["waba"] == "waba-a"

    # A row from before waba_id existed is claimed, not re-imported into a unique-index clash.
    legacy = controller.Template(name="old", language="en_US", category="UTILITY", components={},
                                 status="PENDING", meta_template_id="900", waba_id=None, channel="whatsapp")
    session = fake_session(found=legacy)
    with patch.object(controller, "_fetch_template", AsyncMock()) as fetch:
        await controller._handle_change(session, "message_template_status_update", event, [5], "waba-a")
    fetch.assert_not_awaited()
    assert (legacy.waba_id, legacy.status) == ("waba-a", "APPROVED")

    session = fake_session()
    with patch.object(controller, "_fetch_template", AsyncMock()) as fetch:
        gone = {"message_template_id": 900, "event": "DELETED"}
        assert await controller._handle_change(session, "message_template_status_update", gone, [5], "waba-a") is None
    fetch.assert_not_awaited()
    session.add.assert_not_called()

    for budget, fetched in (([5], None), ([0], REMOTE)):
        with patch.object(controller, "_fetch_template", AsyncMock(return_value=fetched)):
            try:
                await controller._handle_change(fake_session(), "message_template_status_update", event, budget, "waba-a")
                raise AssertionError("an unknown template that can't be fetched must be retried")
            except RuntimeError:
                pass

    hub = InboxNotifications()
    mine, other, inbox = hub.subscribe(templates_channel("waba-a")), hub.subscribe(templates_channel("waba-b")), hub.subscribe(("waba-a", "number"))
    hub.notified(None, 0, "", json.dumps({"waba": "waba-a", "template": "t", "status": "APPROVED", "field": "created"}))
    assert mine.qsize() == 1 and other.qsize() == 0 and inbox.qsize() == 0, "events must reach only their WABA's template sockets"
    print("Template webhooks: all checks passed (offline)")


if __name__ == "__main__":
    asyncio.run(run())

"""Cross-worker commit notifications; a notified browser reloads the latest messages."""
import asyncio
import json
import logging
from contextlib import suppress

from app.core.db import engine

logger = logging.getLogger(__name__)
CHANNEL = "openping_inbox"

def templates_channel(waba: str) -> tuple[str, str]:
    """Template changes are WABA-wide and carry a toast, so they get their own queue per WABA."""
    return ("templates", waba)


class InboxNotifications:
    def __init__(self):
        self.listeners: dict[tuple[str, str], set[asyncio.Queue]] = {}
        self.available = False

    def subscribe(self, scope):
        # Each template event is its own toast; a batch of approvals must not collapse into one.
        queue = asyncio.Queue(maxsize=32 if scope[0] == "templates" else 1)
        self.listeners.setdefault(scope, set()).add(queue)
        return queue

    def unsubscribe(self, scope, queue):
        listeners = self.listeners.get(scope, set())
        listeners.discard(queue)
        if not listeners:
            self.listeners.pop(scope, None)

    def publish(self, scope=None, *, kind="inbox.changed", **data):
        groups = [self.listeners.get(scope, set())] if scope else list(self.listeners.values())
        for listeners in groups:
            for queue in listeners:
                # Notifications only say "reload"; coalescing them loses nothing.
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait({"type": kind, **data})

    def notified(self, connection, pid, channel, payload):
        try:
            message = json.loads(payload)
            if isinstance(message, dict) and isinstance(message.get("waba"), str):
                self.publish(templates_channel(message["waba"]), kind="templates.changed",
                             template=message.get("template"), status=message.get("status"),
                             field=message.get("field"))
                return
            waba, number = message
            if isinstance(waba, str) and isinstance(number, str):
                self.publish((waba, number))
        except (ValueError, TypeError):
            logger.warning("Ignored malformed inbox notification")

    async def run(self):
        delay = 1
        while True:
            try:
                async with engine.connect() as connection:
                    raw = await connection.get_raw_connection()
                    driver = raw.driver_connection
                    disconnected = asyncio.Event()
                    terminated = lambda _: disconnected.set()
                    driver.add_termination_listener(terminated)
                    try:
                        await driver.add_listener(CHANNEL, self.notified)
                        self.available = True
                        delay = 1
                        self.publish(kind="resync")
                        while not disconnected.is_set():
                            try:
                                await asyncio.wait_for(disconnected.wait(), timeout=30)
                            except TimeoutError:
                                await asyncio.wait_for(driver.fetchval("SELECT 1"), timeout=5)
                        raise ConnectionError("Inbox notification connection closed")
                    finally:
                        self.available = False
                        self.publish(kind="unavailable")
                        if not driver.is_closed():
                            driver.remove_termination_listener(terminated)
                            with suppress(Exception):
                                await driver.remove_listener(CHANNEL, self.notified)
                        if driver.is_closed():
                            await connection.invalidate()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Inbox live connection unavailable; retrying in %ss", delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)


notifications = InboxNotifications()

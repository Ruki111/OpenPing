"""Cross-worker commit notifications; a notified browser reloads the latest messages."""
import asyncio
import json
import logging
from contextlib import suppress
from time import monotonic
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from jwt import InvalidTokenError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.auth.security_utility import decode_access_token
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.inbox.service import active_scope
from modules.user.model import User
from modules.user_roles.model import Role

logger = logging.getLogger(__name__)
CHANNEL = "openping_inbox"

def templates_channel(waba: str) -> tuple[str, str]:
    """Template changes are WABA-wide and carry a toast, so they get their own queue per WABA."""
    return ("templates", waba)

AUTH_INTERVAL = 15
router = APIRouter(prefix="/inbox", tags=["inbox"])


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


def allowed_origin(websocket):
    origin = websocket.headers.get("origin", "")
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        return False
    allowed = {settings.frontend_url.rstrip("/"), *settings.resolved_cors_origins}
    scheme = "https" if websocket.url.scheme == "wss" else "http"
    return origin in allowed or (parsed.scheme == scheme and parsed.netloc == websocket.headers.get("host"))


async def authorized_scope(token):
    user_id = decode_access_token(token)
    async with AsyncSession(engine) as session:
        user = (await session.exec(select(User.id).join(Role, User.role_id == Role.id)
                                   .where(User.id == user_id))).first()
        if user is None:
            raise InvalidTokenError("Account no longer exists")
        waba, number, _ = await active_scope(session)
        if not waba or not number:
            raise InvalidTokenError("WhatsApp is not connected")
        return waba, number


@router.websocket("/live")
async def live(websocket: WebSocket):
    # HTTP middleware does not authenticate WebSockets; validate cookies and Origin explicitly.
    if not allowed_origin(websocket):
        await websocket.close(code=1008)
        return
    token = websocket.cookies.get(settings.jwt_cookie_name, "")
    try:
        scope = await authorized_scope(token)
    except InvalidTokenError:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    if not notifications.available:
        await websocket.close(code=1013, reason="Live updates temporarily unavailable")
        return
    channel = templates_channel(scope[0]) if websocket.query_params.get("events") == "templates" else scope
    queue = notifications.subscribe(channel)
    receive = asyncio.create_task(websocket.receive())
    pending = asyncio.create_task(queue.get())
    next_auth = monotonic() + AUTH_INTERVAL
    awaiting_pong = False

    async def emit(payload):
        await asyncio.wait_for(websocket.send_json(payload), timeout=5)

    try:
        # Register before ready so the client's catch-up cannot race subscription setup.
        await emit({"type": "ready"})
        while True:
            if monotonic() >= next_auth:
                if await authorized_scope(token) != scope:
                    raise InvalidTokenError("WhatsApp scope changed")
                if awaiting_pong:
                    await websocket.close(code=1013, reason="Heartbeat timed out")
                    break
                next_auth = monotonic() + AUTH_INTERVAL
                await emit({"type": "ping"})
                awaiting_pong = True
            done, _ = await asyncio.wait({receive, pending}, timeout=max(0, next_auth - monotonic()),
                                         return_when=asyncio.FIRST_COMPLETED)
            if receive in done:
                frame = receive.result()
                if frame["type"] == "websocket.disconnect":
                    break
                if frame.get("text") != '{"type":"pong"}':
                    await websocket.close(code=1008, reason="Unsupported frame")
                    break
                awaiting_pong = False
                receive = asyncio.create_task(websocket.receive())
            if pending in done:
                payload = pending.result()
                if payload["type"] == "unavailable":
                    await websocket.close(code=1013, reason="Live updates reconnecting")
                    break
                await emit(payload)
                pending = asyncio.create_task(queue.get())
    except InvalidTokenError:
        await websocket.close(code=4401, reason="Session or WhatsApp connection changed")
    except (WebSocketDisconnect, OSError):
        pass
    except TimeoutError:
        with suppress(Exception):
            await websocket.close(code=1013, reason="Live connection timed out")
    except Exception:
        logger.warning("Inbox live session interrupted")
        with suppress(Exception):
            await websocket.close(code=1013, reason="Live updates temporarily unavailable")
    finally:
        notifications.unsubscribe(channel, queue)
        receive.cancel()
        pending.cancel()
        await asyncio.gather(receive, pending, return_exceptions=True)

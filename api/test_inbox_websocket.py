"""Real WebSocket/PostgreSQL checks; DATABASE_URL must name a fresh openping_tests_ws_* database.
No app workers, provider calls, or production data are used."""
import asyncio
from contextlib import suppress
from datetime import timedelta
import socket
from unittest.mock import AsyncMock, patch

import httpx
import jwt
from fastapi import FastAPI
from sqlalchemy import delete, text, update
from sqlalchemy.engine import make_url
from sqlmodel.ext.asyncio.session import AsyncSession
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from modules.auth.security import create_access_token, create_email_verification_token
from modules.db.session import engine, init_db
from modules.environment_variable_settings import settings
from modules.inbox import realtime, route
from modules.inbox.model import Change, Conversation
from modules.inbox.service import changed
from modules.middlewares.auth import AuthenticationMiddleware
from modules.templates.model import utcnow
from modules.user.model import User
from modules.user_roles.enums import UserRoleType
from modules.user_roles.model import Role
from modules.whatsapp import connection as connections
from modules.whatsapp.model import WhatsAppConnection


async def event(ws):
    while True:
        import json
        data = json.loads(await asyncio.wait_for(ws.recv(), timeout=4))
        if data["type"] != "ping":
            return data
        await ws.send('{"type":"pong"}')


async def quiet(ws):
    try:
        data = await asyncio.wait_for(event(ws), timeout=0.15)
    except TimeoutError:
        return
    raise AssertionError(f"Unexpected event: {data}")


async def wait_until(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


async def run():
    database = make_url(settings.database_url).database or ""
    if not database.startswith("openping_tests_ws_"):
        raise RuntimeError("Use a fresh isolated openping_tests_ws_* database")
    realtime.AUTH_INTERVAL = 1
    settings.jwt_secret_key = "websocket-tests-secret-at-least-32-characters"
    settings.frontend_url = "https://app.test"
    settings.meta_waba_id, settings.meta_phone_number_id = "ws-waba", "ws-number"
    connections._configured.meta_credentials_source = "database"
    await init_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        role = Role(name="ws-test", role_type=UserRoleType.ADMIN, permissions=[])
        session.add(role)
        await session.flush()
        user = User(first_name="WebSocket", last_name="Test", phone={"country_code": "91", "number": "9876543210"},
                    org_name="Tests", address={"country": "IN", "postal_code": "000000", "city": "Test"},
                    email="ws@example.test", password="unused", role_id=role.id, email_verified=True)
        session.add(user)
        await session.flush()
        actor = user.id
        session.add(WhatsAppConnection(waba_id="ws-waba", phone_number_id="ws-number", access_token="unused", app_secret="unused", webhook_verify_token="unused", connected_by=actor))
        c = Conversation(waba_id="ws-waba", phone_number_id="ws-number", profile_name="Customer")
        other = Conversation(waba_id="other-waba", phone_number_id="other-number", profile_name="Other scope")
        session.add(c)
        session.add(other)
        await session.commit()
        cid, other_id = c.id, other.id

    app = FastAPI()
    app.add_middleware(AuthenticationMiddleware)
    app.include_router(realtime.router)
    app.include_router(route.router)
    listener = asyncio.create_task(realtime.notifications.run())
    second = realtime.InboxNotifications()
    second_listener = asyncio.create_task(second.run())
    await wait_until(lambda: realtime.notifications.available and second.available)
    second_queue = second.subscribe(("ws-waba", "ws-number"))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off", ws="websockets-sansio"))
    bound = socket.socket()
    bound.bind(("127.0.0.1", 0))
    port = bound.getsockname()[1]
    serving = asyncio.create_task(server.serve(sockets=[bound]))
    await wait_until(lambda: server.started)
    url = f"ws://127.0.0.1:{port}/inbox/live"
    token = create_access_token(actor)
    headers = {"Cookie": f"{settings.jwt_cookie_name}={token}"}
    checks = []

    def check(label, value=True):
        assert value, label
        checks.append(label)
        print("ok  " + label, flush=True)

    async def rejected(cookie=None, origin="https://app.test"):
        try:
            async with connect(url, origin=origin, additional_headers={"Cookie": f"{settings.jwt_cookie_name}={cookie}"} if cookie else {}):
                raise AssertionError("Unauthenticated WebSocket accepted")
        except InvalidStatus as error:
            assert error.response.status_code == 403

    try:
        await rejected()
        await rejected("broken-token")
        await rejected(token, "https://attacker.test")
        await rejected(token, "null")
        await rejected(token, "https://[bad")
        expired = jwt.encode({"sub": str(actor), "exp": utcnow() - timedelta(seconds=1)}, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
        await rejected(expired)
        await rejected(create_email_verification_token(actor, "ws@example.test"))
        check("missing/invalid/expired/magic-link cookies and hostile origins rejected")

        short_token = jwt.encode({"sub": str(actor), "exp": utcnow() + timedelta(seconds=1)}, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
        async with connect(url, origin="https://app.test", additional_headers={"Cookie": f"{settings.jwt_cookie_name}={short_token}"}) as ws:
            assert await event(ws) == {"type": "ready"}
            try:
                await event(ws)
                raise AssertionError("Expired session retained live access")
            except ConnectionClosed as error:
                assert error.code == 4401
            check("established sockets close when their JWT expires")

        async with connect(url, origin="https://app.test", additional_headers=headers) as ws:
            assert await event(ws) == {"type": "ready"}
            async with AsyncSession(engine) as session:
                await session.exec(update(WhatsAppConnection).values(phone_number_id="changed-number"))
                await session.commit()
            try:
                await event(ws)
                raise AssertionError("Changed sender scope retained live access")
            except ConnectionClosed as error:
                assert error.code == 4401
            async with AsyncSession(engine) as session:
                await session.exec(update(WhatsAppConnection).values(phone_number_id="ws-number"))
                await session.commit()
            check("established sockets close when the active sender changes")

        async with connect(url, origin="https://app.test", additional_headers=headers) as ws, \
                   connect(url, origin="https://app.test", additional_headers=headers) as teammate:
            check("authenticated sockets receive ready", await event(ws) == {"type": "ready"} and await event(teammate) == {"type": "ready"})
            async with AsyncSession(engine) as session:
                conversation = await session.get(Conversation, cid)
                await changed(session, conversation, "message")
                await quiet(ws)
                await quiet(teammate)
                await session.commit()
            check("notifications occur only after commit", await event(ws) == {"type": "inbox.changed"})
            check("all agents see the committed update", await event(teammate) == {"type": "inbox.changed"})
            check("independent process listener receives database notification", await asyncio.wait_for(second_queue.get(), 2) == {"type": "inbox.changed"})

            async with AsyncSession(engine) as session:
                await changed(session, await session.get(Conversation, cid), "rolled-back")
                await session.rollback()
            await quiet(ws)
            await quiet(teammate)
            check("rolled-back changes are not published")
            async with AsyncSession(engine) as session:
                await changed(session, await session.get(Conversation, other_id), "message")
                await session.commit()
            await quiet(ws)
            await quiet(teammate)
            check("other WABA/number notifications never reach this socket")

            for kind in ("status", "media", "reaction", "read"):
                async with AsyncSession(engine) as session:
                    await changed(session, await session.get(Conversation, cid), kind)
                    await session.commit()
                assert await event(ws) == {"type": "inbox.changed"}
                assert await event(teammate) == {"type": "inbox.changed"}
            check("delivery, media, reaction, and shared-read updates are live")

            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener
            try:
                await event(ws)
                raise AssertionError("Disconnected notification source kept socket live")
            except ConnectionClosed as error:
                assert error.code == 1013
            check("notification-source loss closes sockets for reconnect/fallback")

        async with AsyncSession(engine) as session:
            await changed(session, await session.get(Conversation, cid), "offline-change")
            await session.commit()
        listener = asyncio.create_task(realtime.notifications.run())
        await wait_until(lambda: realtime.notifications.available)
        async with connect(url, origin="https://app.test", additional_headers=headers) as ws:
            assert await event(ws) == {"type": "ready"}
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers=headers) as client:
                with patch.object(route, "hydrate", new=AsyncMock(return_value=[])):
                    result = (await client.get(f"/inbox/conversations/{cid}/changes?after_revision=1&limit=2")).json()
                    assert result["has_more"] and result["revision"] == 3
                    result = (await client.get(f"/inbox/conversations/{cid}/changes?after_revision=3")).json()
                    assert result["revision"] == 6 and not result["has_more"]
                    check("durable cursor catches up across pages after disconnect")
                    async with AsyncSession(engine) as session:
                        await session.exec(delete(Change).where(Change.conversation_id == cid))
                        await session.commit()
                    result = (await client.get(f"/inbox/conversations/{cid}/changes?after_revision=1")).json()
                    check("fully expired cursor resets instead of silently missing changes", result["reset"])

            async with AsyncSession(engine) as session:
                await session.exec(update(WhatsAppConnection).values(connected_by=None))
                row = await session.get(User, actor)
                await session.delete(row)
                await session.commit()
            try:
                await event(ws)
                raise AssertionError("Deleted account retained live access")
            except ConnectionClosed as error:
                assert error.code == 4401
            check("open sockets recheck account and session authorization")

        queue = second.subscribe(("bounded", "queue"))
        for _ in range(10000):
            second.publish(("bounded", "queue"))
        check("slow clients have a bounded coalescing queue", queue.qsize() == 1)
        second.unsubscribe(("bounded", "queue"), queue)

        async with AsyncSession(engine) as session:
            await session.exec(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                    "WHERE datname = current_database() AND query LIKE 'LISTEN %openping_inbox_changes%'"))
        await wait_until(lambda: not realtime.notifications.available and not second.available)
        await wait_until(lambda: realtime.notifications.available and second.available)
        check("lost PostgreSQL listener connections recover automatically")
        print(f"{len(checks)} WebSocket checks passed", flush=True)
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, timeout=10)
        for task in (listener, second_listener):
            task.cancel()
        await asyncio.gather(listener, second_listener, return_exceptions=True)
        assert not realtime.notifications.listeners
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())

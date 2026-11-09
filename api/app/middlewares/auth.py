from datetime import datetime, timedelta, timezone

from fastapi import Request
from fastapi.responses import JSONResponse
from jwt import InvalidTokenError
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.security import decode_access_token
from app.core.db import engine
from app.core.settings import settings
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.utils.origins import allowed_origin

_PUBLIC_PATHS = {
    "/health",
    # Not routed by the production Caddyfile; reachable only on the server.
    "/health/analytics",
    "/auth/login",
    "/auth/admin-signup",
    "/auth/logout",
    # Meta calls this one; it authenticates by X-Hub-Signature-256 instead
    # of the session cookie. See app/controllers/webhooks.py.
    "/webhooks/whatsapp",
}


_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# "Last active" in Settings is only as exact as this, which saves a write on every request.
_TOUCH_AFTER = timedelta(minutes=5)


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if request.url.path in _PUBLIC_PATHS:
            return await call_next(request)

        token = request.cookies.get(settings.jwt_cookie_name)
        if not token:
            return JSONResponse(
                status_code=401, content={"detail": "Not authenticated"}
            )

        # Production cookies are SameSite=None, so a form on another site posts with them. Browsers
        # always send Origin on cross-site requests; anything without one isn't a browser.
        if request.method not in _SAFE_METHODS and "origin" in request.headers and not allowed_origin(request):
            return JSONResponse(status_code=403, content={"detail": "Cross-site request refused"})

        try:
            user_id, session_id = decode_access_token(token)
        except InvalidTokenError:
            return JSONResponse(
                status_code=401, content={"detail": "Invalid or expired token"}
            )

        async with AsyncSession(engine) as session:
            # A cookie from before sessions were tracked has none; it dies with its hour.
            signed_in = None
            if session_id is not None:
                sessions = SessionRepository(session)
                signed_in = await sessions.get(session_id, user_id)
                now = datetime.now(timezone.utc)
                if signed_in is not None and now - signed_in.last_seen_at > _TOUCH_AFTER:
                    await sessions.touch(session_id, now)
            # After the touch: its commit would expire a user loaded before it.
            user = await UserRepository(session).get(user_id)

        if user is None or (session_id is not None and signed_in is None):
            return JSONResponse(
                status_code=401, content={"detail": "Not authenticated"}
            )

        # Keep identity as objects on request.state; ASGI's Latin-1 headers cannot carry arbitrary
        # user names.
        request.state.user = user
        request.state.session_id = session_id

        return await call_next(request)

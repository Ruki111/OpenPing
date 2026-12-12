from datetime import datetime, timedelta, timezone

from fastapi import Request
from fastapi.responses import JSONResponse
from jwt import InvalidTokenError
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.core.security import API_TOKEN_PREFIX, decode_access_token, hash_api_token
from app.core.db import engine
from app.core.settings import settings
from app.repositories.api_tokens import ApiTokenRepository
from app.repositories.sessions import SessionRepository
from app.repositories.users import UserRepository
from app.utils.origins import allowed_origin

PUBLIC_PATHS = {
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

# A leaked token mustn't be able to lock its owner out or outlive its revocation: passwords,
# sessions, tokens and session switches need the signed-in browser. Who am I stays open.
_TOKEN_REFUSED = ("/auth/", "/session-switch")
_TOKEN_ALLOWED = {("GET", "/auth/me")}


def token_allowed(method: str, path: str) -> bool:
    return not path.startswith(_TOKEN_REFUSED) or (method, path) in _TOKEN_ALLOWED


# "Last active" in Settings is only as exact as this, which saves a write on every request.
_TOUCH_AFTER = timedelta(minutes=5)


class AuthenticationMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        authorization = request.headers.get("authorization", "")
        if authorization[:7].lower() == "bearer ":
            return await self._api_token(request, call_next, authorization[7:].strip())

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
            sessions = SessionRepository(session)
            signed_in = await sessions.get(session_id, user_id)
            now = datetime.now(timezone.utc)
            if signed_in is not None and now - signed_in.last_seen_at > _TOUCH_AFTER:
                await sessions.touch(session_id, now)
            # After the touch: its commit would expire a user loaded before it.
            user = await UserRepository(session).get(user_id)

        if user is None or signed_in is None:
            return JSONResponse(
                status_code=401, content={"detail": "Not authenticated"}
            )

        # Keep identity as objects on request.state; ASGI's Latin-1 headers cannot carry arbitrary
        # user names.
        request.state.user = user
        request.state.session_id = session_id

        return await call_next(request)

    async def _api_token(self, request: Request, call_next: RequestResponseEndpoint, token: str) -> Response:
        """No CSRF check: browsers never attach an Authorization header on their own."""
        if not token_allowed(request.method, request.url.path):
            return JSONResponse(status_code=403, content={"detail": "Sign in to the app to do this; API tokens can't"})
        if not token.startswith(API_TOKEN_PREFIX):
            return JSONResponse(status_code=401, content={"detail": "Invalid API token"})

        async with AsyncSession(engine) as session:
            tokens = ApiTokenRepository(session)
            row = await tokens.by_hash(hash_api_token(token))
            now = datetime.now(timezone.utc)
            user = None
            if row is not None and (row.expires_at is None or row.expires_at > now):
                user_id = row.user_id  # read before the touch's commit expires the row
                if row.last_used_at is None or now - row.last_used_at > _TOUCH_AFTER:
                    await tokens.touch(row.id, now)
                user = await UserRepository(session).get(user_id)

        if user is None:
            return JSONResponse(status_code=401, content={"detail": "Invalid or expired API token"})

        request.state.user = user
        request.state.session_id = None
        request.state.api_token = True
        return await call_next(request)

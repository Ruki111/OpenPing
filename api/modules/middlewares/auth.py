from fastapi import Request
from fastapi.responses import JSONResponse
from jwt import InvalidTokenError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from modules.auth.security import decode_access_token
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.user.model import User
from modules.user_roles.model import Role

_PUBLIC_PATHS = {
    "/health",
    # Not routed by the production Caddyfile; reachable only on the server.
    "/health/analytics",
    "/auth/login",
    "/auth/admin-signup",
    "/auth/verify-email",
    "/auth/resend-verification",
    "/auth/logout",
    # Meta calls this one; it authenticates by X-Hub-Signature-256 instead
    # of the session cookie. See modules/webhooks/controller.py.
    "/webhooks/whatsapp",
}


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

        try:
            user_id = decode_access_token(token)
        except InvalidTokenError:
            return JSONResponse(
                status_code=401, content={"detail": "Invalid or expired token"}
            )

        async with AsyncSession(engine) as session:
            # One round trip, not two: this runs before every authenticated
            # request, so it is the floor on the whole API's latency.
            row = (
                await session.exec(
                    select(User, Role)
                    .join(Role, User.role_id == Role.id)
                    .where(User.id == user_id)
                )
            ).first()

        if row is None:
            # Either the user was deleted or their role was, and the caller
            # cannot tell the difference or do anything about it either way.
            return JSONResponse(
                status_code=401, content={"detail": "Not authenticated"}
            )

        # Objects, not headers: ASGI headers are latin-1, so stringifying a
        # user here made any non-Latin-1 name a 500 on every request. See
        # modules/middlewares/context.py.
        request.state.user, request.state.role = row

        return await call_next(request)

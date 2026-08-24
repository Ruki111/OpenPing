"""Who is making this request.

The authentication middleware resolves the user and role once and parks the
ORM objects on ``request.state``; everything downstream reads them from here.

Identity used to travel as ``x-user-*`` request headers, which meant every
consumer re-parsed strings and — because ASGI headers are latin-1 — a name
like 李明 raised UnicodeEncodeError inside the middleware and 500'd every
authenticated request for that account.
"""

from fastapi import HTTPException, Request, status

from modules.user.model import User
from modules.user_roles.model import Role


def _from_state(request: Request, attribute: str):
    value = getattr(request.state, attribute, None)
    if value is None:
        # Only reachable if a route is added to _PUBLIC_PATHS but still expects
        # a caller, so it is a wiring bug rather than a client error.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return value


def current_user(request: Request) -> User:
    return _from_state(request, "user")


def current_user_id(request: Request) -> int:
    user_id = current_user(request).id
    assert user_id is not None  # persisted rows always have one
    return user_id


def current_role(request: Request) -> Role:
    return _from_state(request, "role")

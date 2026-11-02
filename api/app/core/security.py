from datetime import UTC, datetime, timedelta
from uuid import UUID

import bcrypt
import jwt
from jwt import InvalidTokenError

from app.core.settings import settings

# bcrypt rejects passwords over 72 bytes, including multibyte characters; enforce this before
# hashing.
PASSWORD_MAX_BYTES = 72
# Enforced when choosing a new password; signup predates it.
PASSWORD_MIN_LENGTH = 8


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed_password.encode())
    except ValueError:
        # Over the byte ceiling, or a stored hash bcrypt cannot parse. Either
        # way this is a failed login, not a server error.
        return False


def create_access_token(user_id: str, session_id: str | None = None) -> str:
    expire = datetime.now(UTC) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": str(user_id), "exp": expire}
    if session_id is not None:
        payload["sid"] = str(session_id)
    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> tuple[str, str | None]:
    """Returns (user_id, session_id). Tokens issued before sessions were tracked have no session."""
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
    # Magic-link tokens are signed with the same key. Without this they would
    # be accepted as session cookies by anything that decodes an access token.
    if "purpose" in payload:
        raise InvalidTokenError("Not an access token")
    sub = payload.get("sub")
    if sub is None:
        raise InvalidTokenError("Missing subject")
    try:
        sid = payload.get("sid")
        return str(UUID(sub)), None if sid is None else str(UUID(sid))
    except (TypeError, ValueError, AttributeError) as error:
        # A token we signed always carries UUID claims, so this means a
        # forged or corrupted one — an auth failure, not a crash.
        raise InvalidTokenError("Invalid subject") from error


_EMAIL_VERIFICATION_PURPOSE = "verify_email"
EMAIL_VERIFICATION_TTL = timedelta(hours=1)


def create_email_verification_token(user_id: str, email: str) -> str:
    payload = {
        "sub": str(user_id),
        "email": email,
        "purpose": _EMAIL_VERIFICATION_PURPOSE,
        "exp": datetime.now(UTC) + EMAIL_VERIFICATION_TTL,
    }
    return jwt.encode(
        payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )


def decode_email_verification_token(token: str) -> tuple[str, str]:
    """Returns (user_id, email). Raises InvalidTokenError on anything else."""
    payload = jwt.decode(
        token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]
    )
    if payload.get("purpose") != _EMAIL_VERIFICATION_PURPOSE:
        raise InvalidTokenError("Not an email verification token")
    try:
        return str(UUID(payload["sub"])), str(payload["email"])
    except (KeyError, TypeError, ValueError) as error:
        raise InvalidTokenError("Invalid verification token") from error

import base64
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken
from jwt import InvalidTokenError

from app.core.settings import settings

# bcrypt rejects passwords over 72 bytes, including multibyte characters; enforce this before
# hashing.
PASSWORD_MAX_BYTES = 72
PASSWORD_MIN_LENGTH = 8


_ENCRYPTED = "enc1:"
_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.credentials_encryption_key.encode()).digest()))


def is_encrypted(value: str) -> bool:
    return value.startswith(_ENCRYPTED)


def encrypt_secret(value: str) -> str:
    return _ENCRYPTED + _fernet.encrypt(value.encode()).decode() if value else value


def decrypt_secret(stored: str) -> str:
    """A value without the prefix is a row init_db hasn't encrypted yet, so it's returned as is."""
    if not is_encrypted(stored):
        return stored
    try:
        return _fernet.decrypt(stored.removeprefix(_ENCRYPTED)).decode()
    except InvalidToken as error:
        raise RuntimeError("Can't decrypt stored WhatsApp credentials: CREDENTIALS_ENCRYPTION_KEY "
                           "isn't the key they were encrypted with.") from error


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed_password.encode())
    except ValueError:
        # Over the byte ceiling, or a stored hash bcrypt cannot parse. Either
        # way this is a failed login, not a server error.
        return False


API_TOKEN_PREFIX = "op_pat_"


def new_api_token() -> str:
    return API_TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_api_token(token: str) -> str:
    # 256 random bits need no salt or slow hash; SHA-256 keeps the per-request lookup cheap.
    return hashlib.sha256(token.encode()).hexdigest()


def create_access_token(user_id: str, session_id: str) -> str:
    expire = datetime.now(UTC) + timedelta(minutes=settings.jwt_expire_minutes)
    return jwt.encode(
        {"sub": str(user_id), "sid": str(session_id), "exp": expire},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> tuple[str, str]:
    """Returns (user_id, session_id). Every login cookie names its session row; without one there
    would be nothing to revoke."""
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
    # Purpose tokens (magic links, which EE still sends) share the key; never take one as a login.
    if "purpose" in payload:
        raise InvalidTokenError("Not an access token")
    sub, sid = payload.get("sub"), payload.get("sid")
    if sub is None or sid is None:
        raise InvalidTokenError("Missing subject or session")
    try:
        return str(UUID(sub)), str(UUID(sid))
    except (TypeError, ValueError, AttributeError) as error:
        # A token we signed always carries UUID claims, so this means a
        # forged or corrupted one — an auth failure, not a crash.
        raise InvalidTokenError("Invalid subject") from error

"""Is this browser request from our own frontend? Checked on WebSocket upgrades and on every
cookie-authenticated write, since production cookies are SameSite=None."""

from urllib.parse import urlsplit

from app.core.settings import settings


def allowed_origin(connection) -> bool:
    """connection: a Request or WebSocket. Its Origin must be the frontend, a CORS origin, or
    this host itself (compared without the scheme: a TLS-terminating proxy hides ours)."""
    origin = connection.headers.get("origin", "")
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        return False
    allowed = {settings.frontend_url.rstrip("/"), *settings.resolved_cors_origins}
    return origin in allowed or parsed.netloc == connection.headers.get("host")

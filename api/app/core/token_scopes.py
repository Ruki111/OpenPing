"""What an API token may do: each scope lists the exact routes it opens. A route no scope lists is
closed to tokens, so a new route stays closed until it's added here. SDKs cover these routes only."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Scope:
    key: str
    label: str
    description: str
    routes: tuple[str, ...]  # "METHOD /path/{id}"


CATALOG = (
    Scope("contacts:read", "View contacts", "List contacts and past imports",
          ("GET /contacts", "GET /contacts/uploads", "GET /contacts/uploads/{id}")),
    Scope("contacts:write", "Add contacts", "Add or import contacts, and opt them out or back in",
          ("POST /contacts", "POST /contacts/uploads", "POST /contacts/uploads/headers",
           "PUT /contacts/{id}/opt-out", "DELETE /contacts/{id}/opt-out")),
    Scope("templates:read", "View templates", "List templates and the variables each one needs",
          ("GET /templates", "GET /broadcasts/templates")),
    Scope("broadcasts:read", "View campaigns", "List campaigns and read or export their reports",
          ("GET /broadcasts", "GET /broadcasts/allowance", "GET /broadcasts/{id}", "GET /broadcasts/{id}/report",
           "GET /broadcasts/{id}/export.csv")),
    Scope("broadcasts:write", "Send campaigns", "Create, test, pause, resume and cancel campaigns",
          ("POST /broadcasts", "POST /broadcasts/test", "POST /broadcasts/media", "POST /broadcasts/preview",
           "POST /broadcasts/{id}/retry", "POST /broadcasts/{id}/pause", "POST /broadcasts/{id}/cancel")),
    Scope("inbox:read", "Read chats", "Read conversations and their attachments",
          ("GET /inbox/conversations", "GET /inbox/conversations/{id}/messages", "GET /inbox/media/{id}")),
    Scope("inbox:write", "Send messages", "Start chats, reply and send attachments",
          ("POST /inbox/conversations", "POST /inbox/conversations/{id}/messages", "POST /inbox/conversations/{id}/read",
           "POST /inbox/media", "POST /inbox/media/{id}/retry")),
)
KEYS = tuple(scope.key for scope in CATALOG)

# Open to every token, whatever its scopes: whose token is this?
ANY_TOKEN = "any"

_routes: list[tuple[str, re.Pattern, str]] = []


def add(key: str, *routes: str) -> None:
    """Open more routes to a scope."""
    for route in routes:
        method, path = route.split(" ")
        # {id} takes only an ID (or the spec's own "{id}"), so a new /broadcasts/<word> isn't opened by /broadcasts/{id}.
        pattern = re.sub(r"\{[^/]+\}", lambda _: r"(?:[0-9a-fA-F-]{32,36}|\{[^/]+\})", path)
        _routes.append((method, re.compile(pattern), key))


add(ANY_TOKEN, "GET /auth/me")
for _scope in CATALOG:
    add(_scope.key, *_scope.routes)


def needed(method: str, path: str) -> str | None:
    """The scope this route needs, ANY_TOKEN, or None when tokens can't use it."""
    return next((key for m, pattern, key in _routes if m == method and pattern.fullmatch(path)), None)


def listed() -> list[dict]:
    return [{"key": s.key, "label": s.label, "description": s.description} for s in CATALOG]

"""Bound multipart parsing as well as the later private-file copy."""
from urllib.parse import parse_qs

from fastapi import HTTPException
from starlette.responses import JSONResponse
from modules.inbox.media_service import LIMITS


class InboxUploadGuard:
    def __init__(self, app):
        self.app = app
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/inbox/media" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        kind = parse_qs(scope.get("query_string", b"").decode("ascii", errors="replace")).get("kind", [""])[0]
        maximum = LIMITS.get(kind, max(LIMITS.values())) + 65536  # multipart headers
        headers = dict(scope.get("headers", []))
        try:
            too_large = int(headers.get(b"content-length", b"0")) > maximum
        except ValueError:
            too_large = True
        if too_large:
            return await JSONResponse({"detail": "Attachment request exceeds the size limit"}, status_code=413)(scope, receive, send)
        if self.active >= 2:
            return await JSONResponse({"detail": "Attachment uploads are busy; retry shortly"}, status_code=429)(scope, receive, send)
        self.active += 1
        consumed = 0
        async def bounded_receive():
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > maximum:
                    raise HTTPException(413, "Attachment request exceeds the size limit")
            return message
        try:
            await self.app(scope, bounded_receive, send)
        finally:
            self.active -= 1

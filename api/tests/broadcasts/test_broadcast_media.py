"""Media upload API and provider-contract checks. No network or database."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from modules.broadcasts.route import router
from modules.environment_variable_settings import settings
from modules.user_roles.enums_model import UserRoleType
from modules.whatsapp import client_service as whatsapp


async def run():
    settings.meta_access_token = "test-token"
    settings.meta_waba_id = "test-waba"
    settings.meta_phone_number_id = "test-sender"
    content = b"\xff\xd8\xfftest-jpeg-content"
    observed = []

    def provider(request):
        assert request.method == "POST" and request.url.path.endswith("/test-sender/media")
        assert request.headers["authorization"] == "Bearer test-token"
        assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
        assert b'name="messaging_product"\r\n\r\nwhatsapp' in request.content
        assert b'name="type"\r\n\r\nimage/jpeg' in request.content
        assert b'filename="banner.jpg"' in request.content and content in request.content
        observed.append(request)
        return httpx.Response(200, json={"id": "1234567"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        result = await whatsapp.upload_message_media(file_name="banner.jpg", file_type="image/jpeg", content=content, client=client)
        assert result == "1234567" and len(observed) == 1
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={}))) as client:
        try:
            await whatsapp.upload_message_media(file_name="banner.jpg", file_type="image/jpeg", content=content, client=client)
        except whatsapp.MetaApiError as error:
            assert error.status_code == 502 and "no media ID" in error.message
        else:
            raise AssertionError("An unconfirmed upload was reported as successful")

    app = FastAPI()
    app.include_router(router)

    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user = SimpleNamespace(id=1)
        request.state.role = SimpleNamespace(
            role_type=UserRoleType.ADMIN if request.headers.get("x-test-admin") else "member",
            permissions=[],
        )
        return await call_next(request)

    with patch("modules.broadcasts.controller.configuration_error", return_value=None), patch.object(
        whatsapp, "upload_message_media", new_callable=AsyncMock, return_value="1234567"
    ) as upload:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tests") as client:
            denied = await client.post("/broadcasts/media", files={"file": ("banner.jpg", content, "image/jpeg")})
            assert denied.status_code == 403
            upload.assert_not_awaited()
            client.headers["x-test-admin"] = "true"
            response = await client.post("/broadcasts/media", files={"file": ("banner.jpg", content, "image/jpeg")})
            assert response.status_code == 200, response.text
            assert response.json() == {"media_id": "1234567", "media_type": "image", "filename": "banner.jpg"}
            upload.assert_awaited_once_with(file_name="banner.jpg", file_type="image/jpeg", content=content)
            upload.reset_mock()
            for filename, body, mime, code in [
                ("empty.jpg", b"", "image/jpeg", 400),
                ("script.html", b"<html>", "text/html", 400),
                ("too-big.jpg", b"x" * (5 * 1024 * 1024 + 1), "image/jpeg", 413),
            ]:
                response = await client.post("/broadcasts/media", files={"file": (filename, body, mime)})
                assert response.status_code == code, response.text
            upload.assert_not_awaited()
            upload.side_effect = whatsapp.MetaApiError(400, {"error": {"code": 131009, "message": "Invalid image"}})
            response = await client.post("/broadcasts/media", files={"file": ("invalid.jpg", content, "image/jpeg")})
            assert response.status_code == 400 and "Invalid image" in response.json()["detail"]
    print("Broadcast media upload: all checks passed (offline)")


if __name__ == "__main__":
    asyncio.run(run())

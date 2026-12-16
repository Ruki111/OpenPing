"""Media upload API and provider-contract checks. No network or database."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from app.routers.broadcasts import router
from app.core.settings import settings
from app.core import whatsapp_client as whatsapp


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
        return await call_next(request)

    with patch("app.services.broadcasts.configuration_error", return_value=None), patch.object(
        whatsapp, "upload_message_media", new_callable=AsyncMock, return_value="1234567"
    ) as upload:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tests") as client:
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
            for status, code in [(400, 190), (401, 1)]:
                upload.side_effect = whatsapp.MetaApiError(status, {"error": {"code": code, "message": "Authentication Error"}})
                response = await client.post("/broadcasts/media", files={"file": ("banner.jpg", content, "image/jpeg")})
                assert response.status_code == 400 and "Update it in Settings" in response.json()["detail"], response.text
    await sample_media()
    print("Broadcast media upload: all checks passed (offline)")


async def sample_media():
    """With no uploaded file, the template's sample is re-uploaded: Meta won't fetch its own link (131053)."""
    from app.services import templates
    from app.utils.message_payload import MissingValue, build_components

    old = "https://scontent.whatsapp.net/old.jpg?oe=1"
    fresh = "https://scontent.whatsapp.net/new.jpg?oe=2"
    template = SimpleNamespace(id="t1", meta_template_id="m1", components={
        "header": {"format": "IMAGE", "example": old, "sample_url": old}, "body": {"text": "Hi"}, "buttons": []})
    meta = {"components": [{"type": "HEADER", "format": "IMAGE", "example": {"header_handle": [fresh]}},
                           {"type": "BODY", "text": "Hi"}]}
    fetched = []

    def cdn(request):
        fetched.append(str(request.url))
        return httpx.Response(200, content=b"jpeg", headers={"content-type": "image/jpeg"})

    real = httpx.AsyncClient
    with patch.object(templates.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(cdn), **kw)), \
            patch.object(whatsapp, "get_message_template", new_callable=AsyncMock, return_value=meta), \
            patch.object(whatsapp, "upload_message_media", new_callable=AsyncMock, return_value="999") as upload:
        variables = await templates.with_sample_media(template, {"body": {"1": "x"}})
        assert fetched == [fresh], fetched
        assert variables == {"body": {"1": "x"}, "header": {"media_id": "999"}}
        upload.assert_awaited_once_with(file_name="sample.jpeg", file_type="image/jpeg", content=b"jpeg",
                                        phone_number_id=None)
        header = build_components(template.components, variables)[0]
        assert header == {"type": "header", "parameters": [{"type": "image", "image": {"id": "999"}}]}, header
        # An uploaded file is used as is.
        mine = {"header": {"media_id": "1"}}
        assert await templates.with_sample_media(template, mine) is mine and upload.await_count == 1

    with patch.object(templates.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(403)), **kw)), \
            patch.object(whatsapp, "get_message_template", new_callable=AsyncMock, side_effect=RuntimeError):
        try:
            await templates.with_sample_media(template, {})
        except MissingValue as error:
            assert "Upload the file instead" in str(error)
        else:
            raise AssertionError("A sample that could not be fetched was reported as sent")


if __name__ == "__main__":
    asyncio.run(run())

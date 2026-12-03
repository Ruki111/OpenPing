"""Embedded Signup endpoint and feature flag. Meta is mocked at the Graph call; no database."""

import asyncio
import hashlib
import hmac
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from pydantic import ValidationError

from app.core import whatsapp_connection as connection
from app.core.db import get_session
from app.core.settings import Settings
from app.core.whatsapp_client import MetaApiError
from app.models.ids import new_id
from app.models.whatsapp import WhatsAppConnection
from app.routers.whatsapp import router

APP_SECRET = "es-app-secret"
BODY = {"code": "meta-code", "waba_id": "444", "phone_number_id": "555", "pin": "123456"}


def config(**values) -> Settings:
    defaults = dict(
        app_env="development", jwt_secret_key="test-secret-for-configuration-only",
        meta_credentials_source="database", meta_graph_version="v21.0",
        meta_access_token="", meta_waba_id="", meta_phone_number_id="", meta_webhook_verify_token="",
        is_whatsapp_embedded_signup_turned_on=True, meta_app_id="1001",
        meta_app_secret=APP_SECRET, meta_embedded_signup_config_id="2002",
    )
    return Settings(_env_file=None, **(defaults | values))


class FakeGraph:
    """Answers the Graph paths Embedded Signup calls and records them."""

    def __init__(self, *, numbers=("555",), on_biz_app=False, register_error=None):
        self.numbers, self.on_biz_app, self.register_error = numbers, on_biz_app, register_error
        self.calls: list[tuple[str, str, dict]] = []

    async def __call__(self, client, method, path, **kwargs):
        self.calls.append((method, path, {"token": client.access_token, "proof": client.appsecret_proof, **kwargs}))
        if path == "444/phone_numbers":
            return {"data": [{"id": n, "display_phone_number": "+15550001111", "verified_name": "Acme"} for n in self.numbers]}
        if path == "555" and method == "GET":
            return {"id": "555", "is_on_biz_app": self.on_biz_app}
        if path == "444/subscribed_apps":
            return {"success": True}
        if path == "555/register":
            if self.register_error:
                raise self.register_error
            return {"success": True}
        raise AssertionError(f"unexpected Graph call {method} {path}")

    def paths(self) -> list[str]:
        return [f"{method} {path}" for method, path, _ in self.calls]


async def run():
    app = FastAPI()
    app.include_router(router)

    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user = SimpleNamespace(id="user-1")
        return await call_next(request)

    async def no_session():
        yield None

    app.dependency_overrides[get_session] = no_session
    saved = WhatsAppConnection(
        id=new_id(), access_token="business-token", waba_id="444", phone_number_id="555",
        app_secret=APP_SECRET, webhook_verify_token="verify", display_phone_number="+15550001111",
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tests") as client:
        async def status_of(cfg: Settings) -> dict:
            with patch.object(connection, "_configured", cfg), patch.object(
                connection, "get_connection", new_callable=AsyncMock, return_value=None
            ):
                return (await client.get("/whatsapp/connection")).json()

        async def post(cfg: Settings, body=BODY, graph: FakeGraph | None = None, exchange=None):
            graph = graph or FakeGraph()
            exchange = exchange or AsyncMock(return_value="business-token")
            with patch.object(connection, "_configured", cfg), patch.object(
                connection.whatsapp, "exchange_code", exchange
            ), patch.object(connection.whatsapp.WhatsApp, "request", autospec=True, side_effect=graph.__call__), patch.object(
                connection, "save_connection", new_callable=AsyncMock, return_value=saved
            ) as save:
                return await client.post("/whatsapp/embedded-signup", json=body), graph, exchange, save

        # Off by default: the setting's own default, not only this test's config.
        assert Settings(_env_file=None).is_whatsapp_embedded_signup_turned_on is False
        off = config(is_whatsapp_embedded_signup_turned_on=False)
        assert (await status_of(off))["embedded_signup"] is None
        response, graph, exchange, save = await post(off)
        assert response.status_code == 404, response.text
        # Turned off answers 404 before it reads the body, so a bad body does not show the route.
        response, *_ = await post(off, body={"pin": "x"})
        assert response.status_code == 404, response.text
        exchange.assert_not_awaited()
        save.assert_not_awaited()

        # On: the browser gets only public values, never the app secret.
        public = (await status_of(config()))["embedded_signup"]
        assert public == {"app_id": "1001", "config_id": "2002", "graph_version": "v21.0"}

        # On but incomplete: startup stops and names what is missing.
        try:
            config(meta_embedded_signup_config_id=" ", meta_app_secret="")
            raise AssertionError("incomplete Embedded Signup settings were accepted")
        except ValidationError as error:
            assert "META_APP_SECRET" in str(error) and "META_EMBEDDED_SIGNUP_CONFIG_ID" in str(error)

        # Credentials from the environment cannot be replaced by a signup.
        env_source = config(meta_credentials_source="environment", meta_access_token="t", meta_waba_id="1", meta_phone_number_id="2")
        assert (await status_of(env_source))["embedded_signup"] is None
        response, _, exchange, _ = await post(env_source)
        assert response.status_code == 409, response.text
        exchange.assert_not_awaited()

        # Bad input never reaches Meta.
        for bad in ({"pin": "12345"}, {"pin": "١٢٣٤٥٦"}, {"pin": "12345a"}, {"waba_id": "44a"},
                    {"phone_number_id": ""}, {"code": ""}, {"code": "x" * 2049}):
            response, _, exchange, save = await post(config(), body=BODY | bad)
            assert response.status_code == 422, (bad, response.text)
            exchange.assert_not_awaited()
            save.assert_not_awaited()

        # Success: exchange, check, register, subscribe, then save; secrets never in the reply.
        response, graph, exchange, save = await post(config())
        assert response.status_code == 200, response.text
        exchange.assert_awaited_once_with("meta-code", app_id="1001", app_secret=APP_SECRET, graph_version="v21.0")
        assert graph.paths() == ["GET 444/phone_numbers", "GET 555", "POST 555/register", "POST 444/subscribed_apps"]
        proof = hmac.new(APP_SECRET.encode(), b"business-token", hashlib.sha256).hexdigest()
        assert all(call["token"] == "business-token" for _, _, call in graph.calls)
        assert graph.calls[0][2]["proof"] == proof
        assert graph.calls[2][2]["json"] == {"messaging_product": "whatsapp", "pin": "123456"}
        kwargs = save.await_args.kwargs
        assert kwargs["access_token"] == "business-token" and kwargs["app_secret"] == APP_SECRET
        assert kwargs["waba_id"] == "444" and kwargs["phone_number_id"] == "555" and kwargs["user_id"] == "user-1"
        assert kwargs["webhook_verify_token"] is None  # keeps the token already pasted into Meta
        assert "business-token" not in response.text and APP_SECRET not in response.text
        assert response.json()["connected"] is True

        # The number the browser names must belong to the WABA the token can read.
        response, graph, _, save = await post(config(), graph=FakeGraph(numbers=("999",)))
        assert response.status_code == 400, response.text
        assert "does not belong" in response.json()["detail"]
        assert "POST 555/register" not in graph.paths()
        save.assert_not_awaited()

        # A WhatsApp Business app (coexistence) number must not be registered again.
        response, graph, _, save = await post(config(), graph=FakeGraph(on_biz_app=True))
        assert response.status_code == 400, response.text
        assert "WhatsApp Business app" in response.json()["detail"]
        assert graph.paths() == ["GET 444/phone_numbers", "GET 555"]
        save.assert_not_awaited()

        # An expired or reused code: Meta's message, a 400, nothing saved.
        expired = AsyncMock(side_effect=MetaApiError(400, {"error": {"code": 100, "message": "This authorization code has expired."}}))
        response, graph, _, save = await post(config(), exchange=expired)
        assert response.status_code == 400 and "expired" in response.json()["detail"], response.text
        assert graph.calls == []
        save.assert_not_awaited()

        # Meta unreachable: a 502, nothing saved.
        unreachable = AsyncMock(side_effect=MetaApiError(502, {"error": {"message": f"Could not reach the Graph API: ...client_secret={APP_SECRET}"}}))
        response, _, _, save = await post(config(), exchange=unreachable)
        assert response.status_code == 502, response.text
        assert APP_SECRET not in response.text
        save.assert_not_awaited()

        # A PIN that does not match the number's two-step PIN: not saved, so the number is not
        # shown as ready to send, and webhooks are not turned on for it.
        wrong_pin = MetaApiError(400, {"error": {"code": 133005, "message": "Two step verification PIN Mismatch."}})
        response, graph, _, save = await post(config(), graph=FakeGraph(register_error=wrong_pin))
        assert response.status_code == 400 and "PIN" in response.json()["detail"], response.text
        assert "POST 444/subscribed_apps" not in graph.paths()
        save.assert_not_awaited()

    print("Embedded Signup: all checks passed (offline)")


if __name__ == "__main__":
    asyncio.run(run())

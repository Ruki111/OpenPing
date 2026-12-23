"""Credential-source regression checks. No database or provider calls."""

import asyncio
import hashlib
import hmac
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import ValidationError

from app.core.settings import Settings
from app.core.settings import settings
from app.core import security
from app.core import whatsapp_connection as connection
from app.core.whatsapp_client import MetaApiError
from app.models.ids import new_id
from app.models.whatsapp import EncryptedString, WhatsAppConnection
from app.routers.whatsapp import router
from app.core.db import get_session
from app.routers.broadcasts import router as broadcasts_router


def config(**values) -> Settings:
    defaults = dict(
        app_env="development", jwt_secret_key="test-secret-for-configuration-only",
        credentials_encryption_key="test-credentials-key-for-configuration-only",
        meta_credentials_source="auto",
        meta_access_token="", meta_waba_id="", meta_phone_number_id="",
        meta_app_secret="", meta_webhook_verify_token="",
    )
    return Settings(_env_file=None, **(defaults | values))


async def run():
    # Stored credentials are encrypted in the database and plain in Python, including legacy rows.
    encrypted = security.encrypt_secret("stored-token")
    assert security.is_encrypted(encrypted) and "stored-token" not in encrypted
    assert security.decrypt_secret(encrypted) == "stored-token"
    assert security.decrypt_secret("legacy-plain") == "legacy-plain"
    column = EncryptedString()
    bound = column.process_bind_param("stored-secret", None)
    assert bound.startswith("enc1:") and "stored-secret" not in bound
    assert column.process_result_value(bound, None) == "stored-secret"
    for bad_key in ("", "change-me-too", " " * 40, "too-short"):
        try:
            config(app_env="production", credentials_encryption_key=bad_key)
            raise AssertionError("a production deployment accepted a public or weak credentials key")
        except ValidationError as error:
            assert "CREDENTIALS_ENCRYPTION_KEY" in str(error)
    config(app_env="production")

    environment = config(
        meta_access_token="environment-token", meta_waba_id="222",
        meta_phone_number_id="333", meta_app_secret="environment-secret",
    )
    stored = WhatsAppConnection(
        id=new_id(), access_token="old-database-token", waba_id="444", phone_number_id="555",
        app_secret="database-secret", webhook_verify_token="verify",
    )
    assert connection.uses_environment(environment)
    assert not connection.uses_environment(config(app_env="production", meta_access_token="env-token"))
    assert not connection.uses_environment(config(meta_credentials_source="database", meta_access_token="env-token"))
    assert not connection.uses_environment(config())

    with patch.object(connection, "_configured", environment), patch.object(
        connection, "get_connection", new_callable=AsyncMock, return_value=stored
    ) as read_database:
        for _ in range(2):
            active = await connection.load_into_settings(None)
            assert active.access_token == "environment-token"
            assert settings.meta_phone_number_id == "333"
        read_database.assert_not_awaited()
        response = connection.public(active, webhook_url="http://tests/webhooks/whatsapp")
        assert response["source"] == "environment"
        assert "access_token" not in response and "app_secret" not in response

        with patch.object(connection, "validate_credentials", new_callable=AsyncMock) as validate:
            validate.side_effect = MetaApiError(400, {"error": {"code": 100, "message": "Wrong WABA"}})
            await connection.load_into_settings(None, validate_environment=True)
            assert connection.configuration_error() == "Wrong WABA"
            from app.services.broadcasts import _require_sending_configured
            try:
                _require_sending_configured()
            except HTTPException as error:
                assert error.status_code == 503
            else:
                raise AssertionError("Invalid WABA allowed a broadcast")
            validate.side_effect = None
            validate.return_value = {"id": "333", "display_phone_number": "+15550000000"}
            await connection.load_into_settings(None, validate_environment=True)
            assert connection.configuration_error() is None
            _require_sending_configured()

    # The real validate_credentials, with only the Graph call faked: the proof Meta checks, and
    # Meta's proof rejection turned into a clear mismatch.
    with patch.object(connection.whatsapp.WhatsApp, "request", autospec=True, return_value={"data": [{"id": "555"}]}) as graph:
        number = await connection.validate_credentials(
            access_token="token", waba_id="444", phone_number_id="555", app_secret="secret"
        )
        assert number == {"id": "555"}
        proof = graph.await_args.args[0].appsecret_proof
        assert proof == hmac.new(b"secret", b"token", hashlib.sha256).hexdigest()
        graph.side_effect = MetaApiError(400, {"error": {"code": 100, "message": "Invalid appsecret_proof provided in the API argument"}})
        try:
            await connection.validate_credentials(access_token="token", waba_id="444", phone_number_id="555", app_secret="other")
        except connection.AppSecretMismatch as error:
            assert error.message == "The app secret doesn't match this access token's Meta app."
        else:
            raise AssertionError("A rejected appsecret_proof was not reported as a mismatch")
        graph.side_effect = MetaApiError(400, {"error": {"code": 190, "message": "Token expired"}})
        try:
            await connection.validate_credentials(access_token="token", waba_id="444", phone_number_id="555", app_secret="secret")
        except MetaApiError as error:
            assert not isinstance(error, connection.AppSecretMismatch) and error.message == "Token expired"
        else:
            raise AssertionError("Other Meta errors must pass through")

    with patch.object(connection, "_configured", config(meta_access_token="partial")):
        assert await connection.load_into_settings(None) is None
        assert "META_WABA_ID" in connection.configuration_error()
        assert not settings.meta_sending_configured

    with patch.object(connection, "_configured", config(app_env="production", meta_access_token="ignored")), patch.object(
        connection, "get_connection", new_callable=AsyncMock, return_value=stored
    ) as read_database:
        active = await connection.load_into_settings(None)
        assert active is stored
        assert settings.meta_access_token == "old-database-token"
        assert connection.configuration_error() is None
        read_database.assert_awaited_once()

    app = FastAPI()
    app.include_router(router)
    app.include_router(broadcasts_router)

    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user = SimpleNamespace(id=new_id())
        return await call_next(request)

    async def session_override():
        yield None

    app.dependency_overrides[get_session] = session_override
    body = dict(access_token="frontend-token", waba_id="444", phone_number_id="555", app_secret="frontend-secret")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tests") as client:
        with patch.object(connection, "_configured", environment):
            response = await client.get("/whatsapp/connection")
            assert response.json()["source"] == "environment"
            assert response.json()["phone_number_id"] == "333"
            assert (await client.put("/whatsapp/connection", json=body)).status_code == 409
            assert (await client.delete("/whatsapp/connection")).status_code == 409

            with patch.object(connection, "validate_credentials", new_callable=AsyncMock) as validate, patch(
                "app.core.whatsapp_client.send_template_message", new_callable=AsyncMock
            ) as send, patch(
                "app.core.whatsapp_connection.active_scope", new_callable=AsyncMock, return_value=("222", "333", None)
            ):
                validate.side_effect = MetaApiError(400, {"error": {"code": 100, "message": "Wrong WABA"}})
                await connection.load_into_settings(None, validate_environment=True)
                response = await client.post(
                    "/broadcasts", json={"name": "Invalid configuration", "template_id": new_id(), "contact_ids": [new_id()]}
                )
                assert response.status_code == 503, response.text
                assert "Wrong WABA" in response.json()["detail"]
                send.assert_not_awaited()

        with patch.object(connection, "_configured", config(app_env="production")), patch.object(
            connection, "validate_credentials", new_callable=AsyncMock, return_value={"id": "555"}
        ) as validate, patch.object(
            connection, "subscribe_waba", new_callable=AsyncMock
        ) as subscribe, patch.object(
            connection, "save_connection", new_callable=AsyncMock, return_value=stored
        ) as save:
            response = await client.put("/whatsapp/connection", json=body)
            assert response.status_code == 200, response.text
            assert response.json()["source"] == "database"
            assert "frontend-token" not in response.text and "frontend-secret" not in response.text
            validate.assert_awaited_once_with(
                access_token="frontend-token", waba_id="444", phone_number_id="555", app_secret="frontend-secret"
            )
            subscribe.assert_awaited_once()
            save.assert_awaited_once()

            # An edit leaves the secrets blank: the stored ones are reused, never echoed.
            validate.reset_mock()
            save.reset_mock()
            with patch.object(connection, "get_connection", new_callable=AsyncMock, return_value=stored):
                edit = dict(body, access_token="", app_secret=None, waba_id="777")
                response = await client.put("/whatsapp/connection", json=edit)
                assert response.status_code == 200, response.text
                validate.assert_awaited_once_with(
                    access_token="old-database-token", waba_id="777", phone_number_id="555", app_secret="database-secret"
                )
                assert "old-database-token" not in response.text
            with patch.object(connection, "get_connection", new_callable=AsyncMock, return_value=None):
                response = await client.put("/whatsapp/connection", json=dict(body, app_secret=""))
                assert response.status_code == 422, response.text

            # A proof mismatch names the saved secret when the user left the field blank.
            validate.side_effect = connection.AppSecretMismatch(
                400, {"error": {"code": 100, "message": "The app secret doesn't match this access token's Meta app."}}
            )
            with patch.object(connection, "get_connection", new_callable=AsyncMock, return_value=stored):
                response = await client.put("/whatsapp/connection", json=dict(body, app_secret=""))
                assert response.status_code == 400, response.text
                assert "saved app secret" in response.json()["detail"]
            response = await client.put("/whatsapp/connection", json=body)
            assert response.status_code == 400, response.text
            assert response.json()["detail"] == "The app secret doesn't match this access token's Meta app."
    print("WhatsApp credential sources: all checks passed (offline)")


if __name__ == "__main__":
    asyncio.run(run())

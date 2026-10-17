"""Resolve the WhatsApp connection and mirror it into runtime settings.

The Graph client, the template and broadcast controllers and the webhook all
read `settings.meta_*`. Rather than thread a connection object through every
one of them, the selected connection is applied at startup and when it changes.
Development may use environment credentials; production's default is the
connection saved through onboarding. Credentials from the two sources are
never combined.

The mirror is per process. `GET /whatsapp/connection` re-applies the row, so a
worker that missed a change catches up on the next dashboard load.
"""

import logging
import secrets
from datetime import datetime

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings
from modules.environment_variable_settings.settings import Settings
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp
from modules.whatsapp.model import WhatsAppConnection

logger = logging.getLogger(__name__)
# Preserve the original configuration: settings.meta_* is the mutable runtime
# mirror, so reading it to choose a source would mistake a loaded DB token for
# an environment token on the next dashboard request.
_configured = Settings()
_configuration_error: str | None = None
_environment_phone: dict = {}


def uses_environment(config: Settings | None = None) -> bool:
    config = config or _configured
    if config.meta_credentials_source != "auto":
        return config.meta_credentials_source == "environment"
    return config.app_env == "development" and any(
        (config.meta_access_token, config.meta_waba_id, config.meta_phone_number_id)
    )


def environment_connection(config: Settings | None = None) -> WhatsAppConnection:
    config = config or _configured
    missing = [
        key for key in ("META_ACCESS_TOKEN", "META_WABA_ID", "META_PHONE_NUMBER_ID")
        if not getattr(config, key.lower()).strip()
    ]
    if missing:
        raise ValueError(f"Environment WhatsApp connection is incomplete: set {', '.join(missing)}")
    return WhatsAppConnection(
        access_token=config.meta_access_token.strip(),
        waba_id=config.meta_waba_id.strip(),
        phone_number_id=config.meta_phone_number_id.strip(),
        app_secret=config.meta_app_secret.strip(),
        webhook_verify_token=config.meta_webhook_verify_token.strip(),
        display_phone_number=_environment_phone.get("display_phone_number"),
        verified_name=_environment_phone.get("verified_name"),
    )


def configuration_error() -> str | None:
    return _configuration_error


def apply_to_settings(connection: WhatsAppConnection | None) -> None:
    settings.meta_access_token = connection.access_token if connection else ""
    settings.meta_waba_id = connection.waba_id if connection else ""
    settings.meta_phone_number_id = connection.phone_number_id if connection else ""
    settings.meta_app_secret = connection.app_secret if connection else ""
    settings.meta_webhook_verify_token = (
        connection.webhook_verify_token if connection else ""
    )


async def get_connection(session: AsyncSession) -> WhatsAppConnection | None:
    return (await session.exec(select(WhatsAppConnection))).first()


async def load_into_settings(
    session: AsyncSession, *, validate_environment: bool = False
) -> WhatsAppConnection | None:
    global _configuration_error, _environment_phone
    if uses_environment():
        try:
            connection = environment_connection()
        except ValueError as error:
            _configuration_error = str(error)
            apply_to_settings(None)
            return None
        apply_to_settings(connection)
        if validate_environment:
            try:
                _environment_phone = await validate_credentials(
                    access_token=connection.access_token,
                    waba_id=connection.waba_id,
                    phone_number_id=connection.phone_number_id,
                )
                _configuration_error = None
                connection.display_phone_number = _environment_phone.get("display_phone_number")
                connection.verified_name = _environment_phone.get("verified_name")
            except whatsapp.MetaApiError as error:
                _configuration_error = error.message
                logger.warning("Environment WhatsApp validation failed (Meta code %s)", error.code)
        return connection

    _configuration_error = None
    connection = await get_connection(session)
    apply_to_settings(connection)
    return connection


async def validate_credentials(
    *, access_token: str, waba_id: str, phone_number_id: str
) -> dict:
    """Prove the token reaches the WABA and that the number belongs to it.

    Returns the phone number's Graph record. Raises MetaApiError, whose
    message is Meta's own — "invalid OAuth access token" is more useful to the
    user than anything we could paraphrase.
    """
    numbers = await whatsapp._request(
        "GET",
        f"{waba_id}/phone_numbers",
        access_token=access_token,
        params={"fields": "id,display_phone_number,verified_name", "limit": 100},
    )
    for number in numbers.get("data") or []:
        if str(number.get("id")) == phone_number_id:
            return number
    raise whatsapp.MetaApiError(
        400,
        {
            "error": {
                "code": 100,
                "message": "That phone number ID does not belong to this "
                "WhatsApp Business Account.",
            }
        },
    )


async def subscribe_waba(*, access_token: str, waba_id: str) -> None:
    """Turn on webhook delivery for the token's app on this WABA."""
    await whatsapp._request(
        "POST", f"{waba_id}/subscribed_apps", access_token=access_token
    )


async def save_connection(
    session: AsyncSession,
    *,
    user_id: int,
    waba_id: str,
    phone_number_id: str,
    access_token: str,
    app_secret: str,
    webhook_verify_token: str | None,
    phone: dict,
) -> WhatsAppConnection:
    connection = await get_connection(session)
    if connection is None:
        connection = WhatsAppConnection(
            waba_id=waba_id,
            phone_number_id=phone_number_id,
            access_token=access_token,
            app_secret=app_secret,
            webhook_verify_token="",
        )

    connection.waba_id = waba_id
    connection.phone_number_id = phone_number_id
    connection.access_token = access_token
    connection.app_secret = app_secret
    # Kept across reconnects unless the user supplies one: it is already
    # pasted into the Meta dashboard, and rotating it silently breaks that.
    connection.webhook_verify_token = (
        webhook_verify_token
        or connection.webhook_verify_token
        or secrets.token_urlsafe(24)
    )
    connection.display_phone_number = phone.get("display_phone_number")
    connection.verified_name = phone.get("verified_name")
    connection.connected_by = user_id
    connection.updated_at = utcnow()

    session.add(connection)
    await session.commit()
    await session.refresh(connection)
    apply_to_settings(connection)
    return connection


async def delete_connection(session: AsyncSession) -> None:
    connection = await get_connection(session)
    if connection is not None:
        await session.delete(connection)
        await session.commit()
    apply_to_settings(None)


def token_hint(token: str) -> str:
    return f"…{token[-4:]}" if len(token) > 4 else "…"


def public(connection: WhatsAppConnection, *, webhook_url: str, reveal: bool) -> dict:
    """What the API returns. The access token and app secret never leave."""
    body: dict = {
        "connected": True,
        "source": "environment" if connection.id is None else "database",
        "waba_id": connection.waba_id,
        "phone_number_id": connection.phone_number_id,
        "display_phone_number": connection.display_phone_number,
        "verified_name": connection.verified_name,
        "token_hint": token_hint(connection.access_token),
        "connected_at": _iso(connection.updated_at),
    }
    if reveal:
        body["webhook_url"] = webhook_url
        body["webhook_verify_token"] = connection.webhook_verify_token
    return body


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None

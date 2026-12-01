"""Resolve env or DB credentials without mixing; mirror per process into settings.meta_*,
refreshed by connection GET."""

import logging
import secrets
from datetime import datetime

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.settings import settings
from app.core.settings import Settings
from app.models.templates import utcnow
from app.core import whatsapp_client as whatsapp
from app.models.whatsapp import WhatsAppConnection
from app.repositories.whatsapp import WhatsAppConnectionRepository

logger = logging.getLogger(__name__)
# Pristine env config: settings.meta_* is mutated by the mirror, so it can't pick the source.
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
        id=None,  # never stored: public() tells it from a stored connection by this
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
    return await WhatsAppConnectionRepository(session).get()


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


async def reload_into_settings(session: AsyncSession) -> None:
    """For a worker process: pick up a connection saved or changed in the api since it started.
    Keeps the worker's startup credentials while nothing is connected in development."""
    if await get_connection(session) is not None or uses_environment() or settings.app_env == "production":
        await load_into_settings(session)


class AppSecretMismatch(whatsapp.MetaApiError):
    """Meta rejected the appsecret_proof: the app secret is from another Meta app than the token."""


async def validate_credentials(
    *, access_token: str, waba_id: str, phone_number_id: str, app_secret: str | None = None
) -> dict:
    """Verify token access and number ownership; return the number's Graph record or raise
    MetaApiError."""
    # The secret signs the call: Meta rejects a wrong proof, so a secret from another app fails
    # here instead of silently failing every webhook signature later.
    try:
        numbers = await whatsapp.connect(access_token, app_secret=app_secret or None).list_phone_numbers(
            waba_id=waba_id, fields="id,display_phone_number,verified_name", limit=100
        )
    except whatsapp.MetaApiError as error:
        if "appsecret_proof" in error.message:
            raise AppSecretMismatch(400, {"error": {"code": error.code, "message": (
                "The app secret doesn't match this access token's Meta app.")}}) from error
        raise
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


def embedded_signup_missing(config: Settings | None = None) -> list[str]:
    """Env keys Embedded Signup still needs. Its app secret comes from the env, never the stored
    row: the row's secret may belong to another app pasted in earlier."""
    config = config or _configured
    return [
        key for key in ("META_APP_ID", "META_APP_SECRET", "META_EMBEDDED_SIGNUP_CONFIG_ID")
        if not getattr(config, key.lower()).strip()
    ]


def embedded_signup_public(config: Settings | None = None) -> dict | None:
    """What the browser needs to open Meta's pop-up, or None while the feature is off. All of it
    is public: Meta's SDK puts the same values in the page."""
    config = config or _configured
    if (not config.is_whatsapp_embedded_signup_turned_on or uses_environment(config)
            or embedded_signup_missing(config)):
        return None
    return {
        "app_id": config.meta_app_id.strip(),
        "config_id": config.meta_embedded_signup_config_id.strip(),
        "graph_version": config.meta_graph_version,
    }


async def exchange_embedded_signup_code(
    *, code: str, waba_id: str, phone_number_id: str, pin: str, config: Settings | None = None
) -> tuple[str, dict]:
    """Trade the pop-up's code for the business token, check the IDs the browser sent, then
    register the number on Cloud API. Returns (token, phone record)."""
    config = config or _configured
    app_id, app_secret = config.meta_app_id.strip(), config.meta_app_secret.strip()
    token = await whatsapp.exchange_code(
        code, app_id=app_id, app_secret=app_secret, graph_version=config.meta_graph_version
    )
    # The IDs come from the browser; this proves the new token can reach that WABA and number.
    phone = await validate_credentials(
        access_token=token, waba_id=waba_id, phone_number_id=phone_number_id, app_secret=app_secret
    )
    graph = whatsapp.connect(token, app_secret=app_secret)
    # Meta: a WhatsApp Business app (coexistence) number is already registered and must not be
    # registered again. OpenPing does not do the history sync coexistence needs, so refuse it.
    if (await graph.get_phone_number(phone_number_id, fields="is_on_biz_app")).get("is_on_biz_app") is True:
        raise whatsapp.MetaApiError(400, {"error": {"code": 100, "message": (
            "This number is on the WhatsApp Business app. OpenPing supports Cloud API numbers only.")}})
    await subscribe_waba(access_token=token, waba_id=waba_id)
    # A new number cannot send until it is registered; the PIN becomes its two-step PIN, or must
    # match the one already set.
    await graph.register_phone_number(pin, phone_number_id=phone_number_id)
    return token, phone


async def subscribe_waba(*, access_token: str, waba_id: str) -> None:
    """Turn on webhook delivery for the token's app on this WABA."""
    await whatsapp.connect(access_token).subscribe_app_to_waba(waba_id=waba_id)


async def save_connection(
    session: AsyncSession,
    *,
    user_id: str,
    waba_id: str,
    phone_number_id: str,
    access_token: str,
    app_secret: str,
    webhook_verify_token: str | None,
    phone: dict,
) -> WhatsAppConnection:
    repo = WhatsAppConnectionRepository(session)
    connection = await repo.get()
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

    connection = await repo.save(connection)
    apply_to_settings(connection)
    return connection


async def delete_connection(session: AsyncSession) -> None:
    repo = WhatsAppConnectionRepository(session)
    connection = await repo.get()
    if connection is not None:
        await repo.delete(connection)
    apply_to_settings(None)


def token_hint(token: str) -> str:
    return f"…{token[-4:]}" if len(token) > 4 else "…"


def public(connection: WhatsAppConnection, *, webhook_url: str) -> dict:
    """What the API returns. The access token and app secret never leave."""
    return {
        "connected": True,
        "source": "environment" if connection.id is None else "database",
        "waba_id": connection.waba_id,
        "phone_number_id": connection.phone_number_id,
        "display_phone_number": connection.display_phone_number,
        "verified_name": connection.verified_name,
        "token_hint": token_hint(connection.access_token),
        "connected_at": _iso(connection.updated_at),
        "webhook_url": webhook_url,
        "webhook_verify_token": connection.webhook_verify_token,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def active_scope(session: AsyncSession) -> tuple[str, str, WhatsAppConnection | None]:
    """(waba_id, phone_number_id, stored connection) of the number this process sends from."""
    connection = await get_connection(session)
    # Read the authoritative row on each access; another API process may have changed it.
    if connection and not uses_environment():
        return connection.waba_id, connection.phone_number_id, connection
    if not connection and not uses_environment() and settings.app_env == "production":
        return "", "", None
    return settings.meta_waba_id, settings.meta_phone_number_id, connection


async def active_waba_id(session: AsyncSession) -> str | None:
    """The connected WABA, read from the stored row: another API process may have changed it
    since this one mirrored it into settings."""
    waba_id, _, connection = await active_scope(session)
    if connection is not None and not uses_environment():
        # Graph calls read settings; keep them on the WABA these queries are scoped to.
        apply_to_settings(connection)
    return waba_id or None

"""The stored WhatsApp connection, and its mirror in `settings`.

The Graph client, the template and broadcast controllers and the webhook all
read `settings.meta_*`. Rather than thread a connection object through every
one of them, the stored row is applied onto `settings` at startup and whenever
it changes, so there is one source of truth to read.

The mirror is per process. `GET /whatsapp/connection` re-applies the row, so a
worker that missed a change catches up on the next dashboard load.
"""

import secrets
from datetime import datetime

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings
from modules.templates.model import utcnow
from modules.whatsapp import client as whatsapp
from modules.whatsapp.model import WhatsAppConnection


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


async def load_into_settings(session: AsyncSession) -> WhatsAppConnection | None:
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

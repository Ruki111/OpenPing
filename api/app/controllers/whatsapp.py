from fastapi import HTTPException, Request, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.settings import settings
from app.dependencies import current_user_id
from app.core import whatsapp_client as whatsapp
from app.core import whatsapp_connection as connections
from app.schemas.whatsapp import ConnectionRequest, EmbeddedSignupRequest


def _webhook_url(request: Request) -> str:
    base = settings.public_api_url or str(request.base_url)
    return f"{base.rstrip('/')}/webhooks/whatsapp"


async def get_connection(
    request: Request, session: AsyncSession
):
    connection = await connections.load_into_settings(session)
    error = connections.configuration_error()
    embedded_signup = connections.embedded_signup_public()
    if connection is None:
        return {
            "connected": False, "sending_ready": False,
            "source": "environment" if connections.uses_environment() else "database",
            "configuration_error": error,
            "embedded_signup": embedded_signup,
        }
    result = connections.public(connection, webhook_url=_webhook_url(request))
    result["configuration_error"] = error
    result["sending_ready"] = settings.meta_sending_configured and error is None
    result["embedded_signup"] = embedded_signup
    return result


def _require_database_source() -> None:
    if connections.uses_environment():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WhatsApp credentials are managed by the environment. Set META_CREDENTIALS_SOURCE=database and restart the API to manage them through onboarding.",
        )


async def put_connection(
    request: Request,
    body: ConnectionRequest,
    session: AsyncSession,
):
    _require_database_source()

    access_token, app_secret = body.access_token, body.app_secret
    kept_secret = not app_secret
    if not access_token or not app_secret:
        stored = await connections.get_connection(session)
        access_token = access_token or (stored.access_token if stored else None)
        app_secret = app_secret or (stored.app_secret if stored else None)
    if not access_token or not app_secret:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Access token and app secret are required to connect",
        )

    try:
        phone = await connections.validate_credentials(
            access_token=access_token,
            waba_id=body.waba_id,
            phone_number_id=body.phone_number_id,
            app_secret=app_secret,
        )
        await connections.subscribe_waba(
            access_token=access_token, waba_id=body.waba_id
        )
    except connections.AppSecretMismatch as error:
        # A blank secret field means the stored one was used; say so, or the user hunts for the
        # secret they never typed.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "The saved app secret doesn't match this access token's Meta app. "
                "Enter the app secret of the app this token belongs to."
                if kept_secret else error.message
            ),
        ) from error
    except whatsapp.MetaApiError as error:
        raise _meta_http_error(error) from error

    connection = await connections.save_connection(
        session,
        user_id=current_user_id(request),
        waba_id=body.waba_id,
        phone_number_id=body.phone_number_id,
        access_token=access_token,
        app_secret=app_secret,
        webhook_verify_token=body.webhook_verify_token,
        phone=phone,
    )
    return connections.public(connection, webhook_url=_webhook_url(request))


def require_embedded_signup_on() -> None:
    """Route dependency, so a turned-off endpoint answers 404 before it reads the body."""
    if not connections._configured.is_whatsapp_embedded_signup_turned_on:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


async def embedded_signup_token(body: EmbeddedSignupRequest) -> tuple[str, dict]:
    """Finish Meta's side of Embedded Signup: (business token, phone record), or an HTTP error.
    EE saves the result through its own per-organization connect."""
    _require_database_source()
    missing = connections.embedded_signup_missing()
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Embedded Signup is turned on but not configured: set {', '.join(missing)}",
        )
    try:
        return await connections.exchange_embedded_signup_code(
            code=body.code, waba_id=body.waba_id, phone_number_id=body.phone_number_id, pin=body.pin
        )
    except whatsapp.MetaApiError as error:
        if not error.code:
            # Transport errors carry httpx text; the exchange URL holds the app secret, so say less.
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail="Could not reach Meta. Start the signup again."
            ) from error
        raise _meta_http_error(error) from error


async def embedded_signup(request: Request, body: EmbeddedSignupRequest, session: AsyncSession):
    access_token, phone = await embedded_signup_token(body)
    connection = await connections.save_connection(
        session,
        user_id=current_user_id(request),
        waba_id=body.waba_id,
        phone_number_id=body.phone_number_id,
        access_token=access_token,
        app_secret=connections._configured.meta_app_secret.strip(),
        webhook_verify_token=None,
        phone=phone,
    )
    return connections.public(connection, webhook_url=_webhook_url(request))


def _meta_http_error(error: whatsapp.MetaApiError) -> HTTPException:
    """Meta refused the input (400), or could not be reached (502)."""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST if error.code else status.HTTP_502_BAD_GATEWAY,
        detail=error.message,
    )


async def delete_connection(session: AsyncSession):
    _require_database_source()
    await connections.delete_connection(session)
    return {"connected": False}

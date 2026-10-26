from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.environment_variable_settings import settings
from modules.middlewares import current_user_id
from modules.middlewares.permissions import _check_permissions
from modules.user_roles.enums import RolePermission
from modules.whatsapp import client as whatsapp
from modules.whatsapp import connection as connections
from modules.whatsapp.schemas import ConnectionRequest

router = APIRouter(prefix="/whatsapp", tags=["whatsapp"])


def _webhook_url(request: Request) -> str:
    base = settings.public_api_url or str(request.base_url)
    return f"{base.rstrip('/')}/webhooks/whatsapp"


def _can_manage(request: Request) -> bool:
    try:
        _check_permissions(request, RolePermission.MANAGE_WHATSAPP)
    except HTTPException:
        return False
    return True


@router.get("/connection")
async def get_connection(
    request: Request, session: AsyncSession = Depends(get_session)
):
    """Connection status. Any signed-in user may ask — the dashboard gate
    does — but webhook details only go to someone who can manage it."""
    connection = await connections.load_into_settings(session)
    error = connections.configuration_error()
    # Lets the dashboard hide editing from someone the API would refuse.
    can_manage = _can_manage(request)
    if connection is None:
        return {
            "connected": False, "sending_ready": False,
            "source": "environment" if connections.uses_environment() else "database",
            "configuration_error": error, "can_manage": can_manage,
        }
    result = connections.public(
        connection,
        webhook_url=_webhook_url(request),
        reveal=can_manage,
    )
    result["configuration_error"] = error
    result["can_manage"] = can_manage
    result["sending_ready"] = settings.meta_sending_configured and error is None
    return result


def _require_database_source() -> None:
    if connections.uses_environment():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="WhatsApp credentials are managed by the environment. Set META_CREDENTIALS_SOURCE=database and restart the API to manage them through onboarding.",
        )


@router.put("/connection")
async def put_connection(
    request: Request,
    body: ConnectionRequest,
    session: AsyncSession = Depends(get_session),
):
    _check_permissions(request, RolePermission.MANAGE_WHATSAPP)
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
        raise HTTPException(
            status_code=(
                status.HTTP_400_BAD_REQUEST
                if error.code
                else status.HTTP_502_BAD_GATEWAY
            ),
            detail=error.message,
        ) from error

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
    return connections.public(
        connection, webhook_url=_webhook_url(request), reveal=True
    )


@router.delete("/connection")
async def delete_connection(
    request: Request, session: AsyncSession = Depends(get_session)
):
    _check_permissions(request, RolePermission.MANAGE_WHATSAPP)
    _require_database_source()
    await connections.delete_connection(session)
    return {"connected": False}

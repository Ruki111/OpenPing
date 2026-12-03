"""OpenPing's WhatsApp calls: the SDK bound to the stored connection settings."""

import httpx
from whatsapp_sdk import TEMPLATE_FIELDS, WhatsApp, exchange_code
from whatsapp_sdk import WhatsAppError as MetaApiError

from app.core.settings import settings

__all__ = ["TEMPLATE_FIELDS", "MetaApiError", "WhatsApp", "connect", "exchange_code"]


def connect(access_token: str | None = None, **options) -> WhatsApp:
    """The connected account. `access_token` is for validating credentials that are not saved
    yet (onboarding); `options` go to WhatsApp (client, timeout, app_secret)."""
    if access_token is None and not settings.meta_configured:
        raise MetaApiError(503, {"error": {"message": "WhatsApp is not connected. Finish onboarding "
                                           "to add your WhatsApp credentials."}}, retryable=False)
    return WhatsApp(access_token or settings.meta_access_token, waba_id=settings.meta_waba_id,
                    phone_number_id=settings.meta_phone_number_id,
                    graph_version=settings.meta_graph_version, **options)


async def create_message_template(*, parameter_format: str | None = None,
                                  sub_category: str | None = None, **fields) -> dict:
    """Submit a template for review. Returns {id, status, category}."""
    # Empty strings are dropped too: Meta rejects an explicit null on sub_category.
    return await connect().create_message_template(
        parameter_format=parameter_format or None, sub_category=sub_category or None, **fields)


async def update_message_template(meta_template_id: str, *, category: str | None = None,
                                  parameter_format: str | None = None, **fields) -> dict:
    """Replace all components; the prior approved version sends while the edit is reviewed."""
    return await connect().update_message_template(
        meta_template_id, category=category or None, parameter_format=parameter_format or None, **fields)


async def get_message_template(meta_template_id: str, timeout: httpx.Timeout | float | None = None) -> dict:
    """`timeout` matters on the webhook path, where a slow Graph call would blow Meta's delivery
    window and trigger retries."""
    return await connect().get_message_template(meta_template_id, timeout)


async def list_message_templates(limit: int = 100, after: str | None = None) -> dict:
    return await connect().list_message_templates(limit, after)


async def delete_message_template(name: str, meta_template_id: str | None = None) -> dict:
    return await connect().delete_message_template(name, meta_template_id)


async def upload_message_media(*, client: httpx.AsyncClient | None = None, **file) -> str:
    return await connect(client=client).upload_message_media(**file)


async def upload_template_sample(**file) -> str:
    return await connect().upload_template_sample(**file)


async def send_template_message(*, marketing: bool = False, client: httpx.AsyncClient | None = None,
                                **message) -> dict:
    """Send one template; marketing ones go through MM Lite when it's switched on."""
    return await connect(client=client).send_template_message(
        marketing_messages=marketing and settings.meta_use_mm_lite, **message)


async def get_sending_limits(phone_number_id: str) -> dict:
    """Throughput, coexistence, and messaging limit as Meta reports them; absent fields are None."""
    payload = await connect(timeout=10).get_phone_number(
        phone_number_id, fields="throughput,is_on_biz_app,whatsapp_business_manager_messaging_limit")
    throughput = payload.get("throughput")
    level = throughput.get("level") if isinstance(throughput, dict) else None
    return {
        "throughput": str(level) if level else None,
        "is_on_biz_app": payload.get("is_on_biz_app") is True,
        "messaging_limit": payload.get("whatsapp_business_manager_messaging_limit"),
    }


async def send_message(payload: dict, *, phone_number_id: str, client=None, access_token=None) -> dict:
    return await connect(access_token, client=client).send_message(payload, phone_number_id=phone_number_id)


async def mark_message_read(wamid: str, *, phone_number_id: str, access_token=None) -> dict:
    return await connect(access_token).mark_message_read(wamid, phone_number_id=phone_number_id)

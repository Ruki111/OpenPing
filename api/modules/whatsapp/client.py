"""Async WhatsApp Cloud API wrapper for templates, messages, media, limits, and webhook
subscriptions."""

import httpx

from modules.environment_variable_settings import settings

_TIMEOUT = httpx.Timeout(30.0)

# Include review details and components so sync can report rejections and detect external edits.
TEMPLATE_FIELDS = (
    "id,name,status,category,language,quality_score,rejected_reason,"
    "components,parameter_format"
)


class MetaApiError(Exception):
    """A non-2xx response, or a 200 carrying an `error` object."""

    def __init__(self, status_code: int, payload: dict | None) -> None:
        self.status_code = status_code
        self.payload = payload or {}
        error = self.payload.get("error", {})
        self.code = error.get("code")
        self.subcode = error.get("error_subcode")
        self.title = error.get("error_user_title")
        # error_user_msg is the human-readable one ("Variables can't be at the
        # start or end of the template."); `message` is the generic fallback.
        self.message = (
            error.get("error_user_msg")
            or error.get("message")
            or "WhatsApp Cloud API request failed"
        )
        super().__init__(self.message)

    @property
    def detail(self) -> dict:
        return {
            "message": self.message,
            "title": self.title,
            "code": self.code,
            "subcode": self.subcode,
        }


async def _request(
    method: str,
    path: str,
    timeout: httpx.Timeout | float | None = None,
    client: httpx.AsyncClient | None = None,
    access_token: str | None = None,
    **kwargs,
) -> dict:
    """Reuse client for broadcast connection pooling; standalone calls create their own client."""
    # `access_token` is for validating credentials that are not saved yet
    # (onboarding); every other caller uses the stored connection.
    if access_token is None and not settings.meta_configured:
        raise MetaApiError(
            503,
            {
                "error": {
                    "message": "WhatsApp is not connected. Finish onboarding "
                    "to add your WhatsApp credentials."
                }
            },
        )

    url = f"https://graph.facebook.com/{settings.meta_graph_version}/{path}"
    headers = {"Authorization": f"Bearer {access_token or settings.meta_access_token}"}

    owned = client is None
    if owned:
        client = httpx.AsyncClient(timeout=timeout or _TIMEOUT)
    try:
        response = await client.request(
            method, url, headers=headers, timeout=timeout or _TIMEOUT, **kwargs
        )
    except httpx.HTTPError as exc:
        raise MetaApiError(
            502, {"error": {"message": f"Could not reach the Graph API: {exc}"}}
        ) from exc
    finally:
        if owned:
            await client.aclose()

    try:
        payload = response.json()
    except ValueError:
        payload = {}

    if not isinstance(payload, dict):
        # Treat non-object Graph responses as missing payloads so proxy responses cannot escape
        # MetaApiError handling.
        payload = {}

    if response.status_code >= 400 or "error" in payload:
        raise MetaApiError(response.status_code, payload)
    return payload


async def create_message_template(
    *,
    name: str,
    language: str,
    category: str,
    components: list[dict],
    parameter_format: str | None = None,
    sub_category: str | None = None,
    message_send_ttl_seconds: int | None = None,
) -> dict:
    """Submit a template for review. Returns {id, status, category}."""
    payload: dict = {
        "name": name,
        "language": language,
        "category": category,
        "components": components,
    }
    # Omitted rather than sent as null: Meta rejects an explicit null on
    # sub_category, and defaults the other two on its own.
    if parameter_format:
        payload["parameter_format"] = parameter_format
    if sub_category:
        payload["sub_category"] = sub_category
    if message_send_ttl_seconds is not None:
        payload["message_send_ttl_seconds"] = message_send_ttl_seconds

    return await _request(
        "POST", f"{settings.meta_waba_id}/message_templates", json=payload
    )


async def update_message_template(
    meta_template_id: str,
    *,
    components: list[dict],
    category: str | None = None,
    parameter_format: str | None = None,
    message_send_ttl_seconds: int | None = None,
) -> dict:
    """Replace all components; name/language are immutable. The prior approved version sends
    while the edit is reviewed."""
    payload: dict = {"components": components}
    if category:
        payload["category"] = category
    if parameter_format:
        payload["parameter_format"] = parameter_format
    if message_send_ttl_seconds is not None:
        payload["message_send_ttl_seconds"] = message_send_ttl_seconds

    return await _request("POST", str(meta_template_id), json=payload)


async def get_message_template(
    meta_template_id: str, timeout: httpx.Timeout | float | None = None
) -> dict:
    """Fetch one template. `timeout` matters on the webhook path, where a slow
    Graph call would blow Meta's delivery window and trigger retries."""
    return await _request(
        "GET",
        str(meta_template_id),
        timeout=timeout,
        params={"fields": TEMPLATE_FIELDS},
    )


async def list_message_templates(limit: int = 100, after: str | None = None) -> dict:
    params: dict = {"fields": TEMPLATE_FIELDS, "limit": limit}
    if after:
        params["after"] = after
    return await _request(
        "GET", f"{settings.meta_waba_id}/message_templates", params=params
    )


async def delete_message_template(
    name: str, meta_template_id: str | None = None
) -> dict:
    # Without hsm_id Meta deletes every language variant sharing the name.
    params: dict = {"name": name}
    if meta_template_id:
        params["hsm_id"] = str(meta_template_id)
    return await _request(
        "DELETE", f"{settings.meta_waba_id}/message_templates", params=params
    )


async def list_subscribed_apps() -> dict:
    """Apps currently receiving webhooks for this WABA."""
    return await _request("GET", f"{settings.meta_waba_id}/subscribed_apps")


async def subscribe_app_to_waba() -> dict:
    """Subscribe the token's app to WABA webhooks; dashboard configuration alone does not enable
    delivery."""
    return await _request("POST", f"{settings.meta_waba_id}/subscribed_apps")


async def upload_message_media(
    *, file_name: str, file_type: str, content: bytes,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Upload a send-time media asset and return its ID; template review uses a different
    resumable-upload handle."""
    response = await _request(
        "POST", f"{settings.meta_phone_number_id}/media",
        data={"messaging_product": "whatsapp", "type": file_type},
        files={"file": (file_name, content, file_type)}, client=client,
    )
    media_id = response.get("id")
    if not media_id:
        raise MetaApiError(502, {"error": {"message": "Meta returned no media ID"}})
    return str(media_id)


async def send_template_message(
    *,
    to: str,
    name: str,
    language: str,
    components: list[dict] | None = None,
    marketing: bool = False,
    phone_number_id: str | None = None,
    client: httpx.AsyncClient | None = None,
    timeout: httpx.Timeout | float | None = None,
    callback_data: str | None = None,
) -> dict:
    """Send one template via messages or MM Lite with Cloud API fallback. Return Meta's
    response/wamid; callback_data is echoed in delivery webhooks."""
    template: dict = {"name": name, "language": {"code": language}}
    if components:
        template["components"] = components

    payload: dict = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "template",
        "template": template,
    }
    if callback_data:
        payload["biz_opaque_callback_data"] = callback_data

    edge = "messages"
    if marketing and settings.meta_use_mm_lite:
        edge = "marketing_messages"
        payload["product_policy"] = "CLOUD_API_FALLBACK"

    # Pass send timeout explicitly: _request overrides the shared client's default with its
    # template-CRUD timeout.
    return await _request(
        "POST",
        # The broadcast's own number; the connected one for one-off sends.
        f"{phone_number_id or settings.meta_phone_number_id}/{edge}",
        json=payload,
        client=client,
        timeout=timeout,
    )


async def get_sending_limits(phone_number_id: str) -> dict:
    """Fetch throughput, coexistence, and messaging-limit values as Meta reports them; absent
    fields are None."""
    payload = await _request(
        "GET",
        phone_number_id,
        params={"fields": "throughput,is_on_biz_app,whatsapp_business_manager_messaging_limit"},
        timeout=10,
    )
    payload = payload if isinstance(payload, dict) else {}
    throughput = payload.get("throughput")
    level = throughput.get("level") if isinstance(throughput, dict) else None
    return {
        "throughput": str(level) if level else None,
        "is_on_biz_app": payload.get("is_on_biz_app") is True,
        "messaging_limit": payload.get("whatsapp_business_manager_messaging_limit"),
    }


async def _app_id() -> str:
    """The app the stored token belongs to — Resumable Upload is app-scoped."""
    payload = await _request(
        "GET", "debug_token", params={"input_token": settings.meta_access_token}
    )
    app_id = (payload.get("data") or {}).get("app_id")
    if not app_id:
        raise MetaApiError(
            502, {"error": {"message": "Could not determine the Meta app for this token"}}
        )
    return str(app_id)


async def upload_template_sample(
    *, file_name: str, file_type: str, content: bytes
) -> str:
    """Open an app-scoped resumable session and upload sample bytes; return h for the template's
    header_handle."""
    app_id = await _app_id()
    session = await _request(
        "POST",
        f"{app_id}/uploads",
        params={
            "file_name": file_name,
            "file_length": len(content),
            "file_type": file_type,
        },
    )
    upload_id = session.get("id")
    if not upload_id:
        raise MetaApiError(502, {"error": {"message": "Upload session was not opened"}})

    url = f"https://graph.facebook.com/{settings.meta_graph_version}/{upload_id}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0)) as client:
            response = await client.post(
                url,
                headers={
                    # The upload edge wants the OAuth scheme, not Bearer.
                    "Authorization": f"OAuth {settings.meta_access_token}",
                    "file_offset": "0",
                },
                content=content,
            )
    except httpx.HTTPError as exc:
        raise MetaApiError(
            502, {"error": {"message": f"Could not reach the Graph API: {exc}"}}
        ) from exc

    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if response.status_code >= 400 or "error" in payload:
        raise MetaApiError(response.status_code, payload)

    handle = payload.get("h")
    if not handle:
        raise MetaApiError(502, {"error": {"message": "Meta returned no media handle"}})
    return handle


async def send_message(payload: dict, *, phone_number_id: str, client=None, access_token=None) -> dict:
    return await _request("POST", f"{phone_number_id}/messages", json=payload,
                          client=client, access_token=access_token, timeout=httpx.Timeout(15))


async def mark_message_read(wamid: str, *, phone_number_id: str, access_token=None) -> dict:
    return await _request("POST", f"{phone_number_id}/messages", json={
        "messaging_product": "whatsapp", "status": "read", "message_id": wamid}, access_token=access_token)

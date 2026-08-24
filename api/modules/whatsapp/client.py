"""Thin async wrapper over the WhatsApp Cloud API (Graph API).

Only the message-template surface is covered — creation, editing, lookup and
deletion — plus the subscribed_apps edge that turns webhook delivery on for a
WABA.
"""

import httpx

from modules.environment_variable_settings import settings

_TIMEOUT = httpx.Timeout(30.0)

# Fields worth pulling back for a template; quality_score and rejected_reason
# are what make a synced row more useful than the bare status. `components` is
# what lets sync detect edits made outside OpenPing.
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
    method: str, path: str, timeout: httpx.Timeout | float | None = None, **kwargs
) -> dict:
    if not settings.meta_configured:
        raise MetaApiError(
            503,
            {
                "error": {
                    "message": "WhatsApp Cloud API is not configured. Set "
                    "META_ACCESS_TOKEN and META_WABA_ID."
                }
            },
        )

    url = f"https://graph.facebook.com/{settings.meta_graph_version}/{path}"
    headers = {"Authorization": f"Bearer {settings.meta_access_token}"}

    async with httpx.AsyncClient(timeout=timeout or _TIMEOUT) as client:
        try:
            response = await client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise MetaApiError(
                502, {"error": {"message": f"Could not reach the Graph API: {exc}"}}
            ) from exc

    try:
        payload = response.json()
    except ValueError:
        payload = {}

    if not isinstance(payload, dict):
        # Graph answers with an object; a list or bare value means something
        # in front of it answered instead. Treat it as no payload rather than
        # letting `"error" in payload` raise past every `except MetaApiError`.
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
    """Edit a template in place. Returns {success: true, id, category}.

    `components` is a full replacement, not a patch — Meta drops anything the
    payload omits — and `name`/`language` are immutable, which is why neither
    is a parameter here. The template re-enters review; the previously
    approved version keeps sending until the edit clears.
    """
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
    """Turn on webhook delivery for the token's app on this WABA.

    Required once per WABA — without it Meta accepts the webhook config but
    never delivers message_template_status_update events.
    """
    return await _request("POST", f"{settings.meta_waba_id}/subscribed_apps")

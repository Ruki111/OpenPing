from dataclasses import dataclass, field

import httpx
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity

from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.whatsapp.connection import reload_into_settings


# No access token here: activity inputs are stored in plain text in Temporal's history and UI.
@dataclass
class SendTemplateMessageInput:
    phone_number_id: str
    to: str
    template_name: str
    language_code: str
    components: list[dict] = field(default_factory=list)
    graph_version: str = "v21.0"


@activity.defn
async def send_template_message(data: SendTemplateMessageInput) -> dict:
    async with AsyncSession(engine) as session:
        await reload_into_settings(session)
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://graph.facebook.com/{data.graph_version}/{data.phone_number_id}/messages",
            headers={"Authorization": f"Bearer {settings.meta_access_token}"},
            json={
                "messaging_product": "whatsapp",
                "to": data.to,
                "type": "template",
                "template": {
                    "name": data.template_name,
                    "language": {"code": data.language_code},
                    "components": data.components,
                },
            },
        )
    resp.raise_for_status()
    return resp.json()

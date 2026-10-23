from dataclasses import dataclass, field

import httpx
from temporalio import activity


@dataclass
class SendTemplateMessageInput:
    access_token: str
    phone_number_id: str
    to: str
    template_name: str
    language_code: str
    components: list[dict] = field(default_factory=list)
    graph_version: str = "v21.0"


@activity.defn
async def send_template_message(data: SendTemplateMessageInput) -> dict:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://graph.facebook.com/{data.graph_version}/{data.phone_number_id}/messages",
            headers={"Authorization": f"Bearer {data.access_token}"},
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

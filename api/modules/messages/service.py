import httpx

from modules.messages.coordinator import sender_turn
from modules.messages.pacing import pace
from modules.whatsapp import client as whatsapp


class SenderBusy(Exception):
    """Another process holds the number's sender turn."""


class MessageService:
    """Sends WhatsApp messages. Broadcasts, inbox replies and flows go through here.

    Calls whatsapp.<fn> at call time, so tests that patch the client still apply."""

    async def send_template(self, **kwargs) -> dict:
        """See whatsapp.client.send_template_message for the arguments."""
        return await whatsapp.send_template_message(**kwargs)

    async def send(self, payload: dict, *, phone_number_id: str, client: httpx.AsyncClient | None = None,
                   access_token: str | None = None) -> dict:
        """Any Cloud API message body (text, media, reaction, template)."""
        return await whatsapp.send_message(payload, phone_number_id=phone_number_id, client=client,
                                           access_token=access_token)

    async def send_template_now(self, phone_number_id: str, **kwargs) -> dict:
        """One template, right now: takes the number's sender turn (SenderBusy if it's held) and
        waits for its pace."""
        async with sender_turn(phone_number_id) as held:
            if not held:
                raise SenderBusy(phone_number_id)
            speed = await pace(phone_number_id)
            await speed.limiter.acquire()
            return await self.send_template(**kwargs)


def get_message_service() -> MessageService:
    return MessageService()

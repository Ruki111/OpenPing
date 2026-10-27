from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.whatsapp.model import WhatsAppConnection


class WhatsAppConnectionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(self) -> WhatsAppConnection | None:
        return (await self.session.exec(select(WhatsAppConnection))).first()

    async def save(self, connection: WhatsAppConnection) -> WhatsAppConnection:
        self.session.add(connection)
        await self.session.commit()
        await self.session.refresh(connection)
        return connection

    async def delete(self, connection: WhatsAppConnection) -> None:
        await self.session.delete(connection)
        await self.session.commit()

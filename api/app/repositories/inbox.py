import json
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, text, update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.contacts import Contact
from app.core.db import lock
from app.models.inbox import Conversation, MediaAsset, MessageKey
from app.models.templates import utcnow


class InboxRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def flush(self) -> None:
        await self.session.flush()

    async def refresh(self, row) -> None:
        await self.session.refresh(row)

    def add(self, row) -> None:
        self.session.add(row)

    async def lock(self, *parts) -> None:
        await lock(self.session, *parts)

    # Conversations

    async def get_conversation(self, cid: str) -> Conversation | None:
        return await self.session.get(Conversation, cid)

    async def lock_conversation(self, cid: str, *, reload: bool = False) -> Conversation:
        """Row-locked for this transaction; reload overwrites what this session already holds."""
        query = select(Conversation).where(Conversation.id == cid).with_for_update()
        if reload:
            query = query.execution_options(populate_existing=True)
        return (await self.session.exec(query)).one()

    async def last_inbound_at(self, number: str, phone: str) -> datetime | None:
        """When this contact last wrote to this number, from its inbox conversation."""
        return (await self.session.execute(select(func.max(Conversation.last_inbound_at)).where(
            Conversation.phone_number_id == number, Conversation.phone == phone))).scalar_one_or_none()

    async def find_scoped_conversation(
        self, cid: str, waba: str, number: str, *, for_update: bool = False
    ) -> Conversation | None:
        query = select(Conversation).where(Conversation.id == cid, Conversation.waba_id == waba,
                                           Conversation.phone_number_id == number)
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await self.session.exec(query)).first()

    async def conversations_page(
        self, waba: str, number: str, q: str, unread: bool,
        after: tuple[datetime, str] | None, limit: int,
    ) -> list[Conversation]:
        """Newest activity first; limit + 1 rows so the caller can tell if there's another page."""
        query = select(Conversation).where(Conversation.waba_id == waba, Conversation.phone_number_id == number)
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.outerjoin(Contact, Contact.id == Conversation.contact_id).where(or_(
                Conversation.profile_name.ilike(f"%{escaped}%", escape="\\"),
                Conversation.phone.ilike(f"%{escaped}%", escape="\\"), Contact.name.ilike(f"%{escaped}%", escape="\\")))
        if unread:
            query = query.where(Conversation.unread_count > 0)
        if after:
            when, cid = after
            query = query.where(or_(Conversation.last_activity_at < when,
                                    and_(Conversation.last_activity_at == when, Conversation.id < cid)))
        return list((await self.session.exec(
            query.order_by(Conversation.last_activity_at.desc(), Conversation.id.desc()).limit(limit + 1))).all())

    async def bump_revision(self, cid: str) -> int:
        # UPDATE obtains/holds the row lock and increments the database value even
        # if this Session loaded the conversation before another worker committed.
        return (await self.session.execute(update(Conversation).where(Conversation.id == cid)
            .values(revision=Conversation.revision + 1).returning(Conversation.revision))).scalar_one()

    async def notify(self, waba: str, number: str) -> None:
        # PostgreSQL delivers NOTIFY only after commit, including changes made by other API workers.
        await self.session.execute(text("SELECT pg_notify('openping_inbox', :scope)"),
                                   {"scope": json.dumps([waba, number])})

    # Message keys

    async def existing_keys(self, ids: list[str]) -> set[str]:
        return set((await self.session.exec(select(MessageKey.id).where(MessageKey.id.in_(ids)))).all()) if ids else set()

    async def get_key(self, mid: str) -> MessageKey | None:
        return await self.session.get(MessageKey, mid)

    async def find_key(
        self, waba: str, number: str, wamid: str | None, *,
        direction: str | None = None, conversation_id: str | None = None, projected: bool | None = None,
    ) -> MessageKey | None:
        query = select(MessageKey).where(MessageKey.waba_id == waba, MessageKey.phone_number_id == number,
                                         MessageKey.wamid == wamid)
        if direction is not None:
            query = query.where(MessageKey.direction == direction)
        if conversation_id is not None:
            query = query.where(MessageKey.conversation_id == conversation_id)
        if projected is not None:
            query = query.where(MessageKey.projected == projected)
        return (await self.session.exec(query)).first()

    async def keys_page(self, cid: str, before_seq: int | None, limit: int) -> list[MessageKey]:
        """Newest first; limit + 1 rows so the caller can tell if there's more."""
        query = select(MessageKey).where(MessageKey.conversation_id == cid, MessageKey.projected == True)  # noqa: E712
        if before_seq is not None:
            query = query.where(MessageKey.seq < before_seq)
        return list((await self.session.exec(query.order_by(MessageKey.seq.desc()).limit(limit + 1))).all())

    async def count_unread_after(self, cid: str, through: int) -> int:
        return (await self.session.exec(select(func.count()).select_from(MessageKey).where(
            MessageKey.conversation_id == cid, MessageKey.projected == True,  # noqa: E712
            MessageKey.direction == "IN", MessageKey.seq > through))).one()

    async def latest_read_inbound(self, cid: str, read_seq: int) -> MessageKey | None:
        return (await self.session.exec(select(MessageKey).where(MessageKey.conversation_id == cid,
            MessageKey.direction == "IN", MessageKey.projected == True, MessageKey.expired == False,  # noqa: E712
            MessageKey.seq <= read_seq, MessageKey.wamid.is_not(None)).order_by(MessageKey.seq.desc()).limit(1))).first()

    async def keys_to_expire(self, limit: int) -> list[MessageKey]:
        # SQL calendar intervals match ClickHouse's 13-month TTL.
        return list((await self.session.exec(select(MessageKey).where(MessageKey.expired == False,  # noqa: E712
            MessageKey.created_at < text("now() - interval '13 months'")).limit(limit))).all())

    # Media assets

    async def get_asset(self, asset_id: str) -> MediaAsset | None:
        return await self.session.get(MediaAsset, asset_id)

    async def lock_asset(self, asset_id: str) -> MediaAsset | None:
        return (await self.session.exec(select(MediaAsset).where(MediaAsset.id == asset_id).with_for_update())).first()

    async def claim_due_download(self) -> MediaAsset | None:
        return (await self.session.exec(select(MediaAsset).where(MediaAsset.state == "PENDING", MediaAsset.due_at <= utcnow())
            .order_by(MediaAsset.due_at).limit(1).with_for_update(skip_locked=True))).first()

    async def assets_for(
        self, waba: str, number: str, message_ids: list[str], asset_ids: set[str]
    ) -> list[MediaAsset]:
        return list((await self.session.exec(select(MediaAsset).where(
            MediaAsset.waba_id == waba, MediaAsset.phone_number_id == number,
            or_(MediaAsset.message_id.in_(message_ids), MediaAsset.id.in_(asset_ids))))).all())

    async def assets_to_expire(self, limit: int) -> list[MediaAsset]:
        """Past the 13-month TTL, or uploaded a day ago and never attached to a message. A campaign's
        file has no message but came from Meta (a provider ID), so it keeps the 13 months."""
        return list((await self.session.exec(select(MediaAsset).where(MediaAsset.state != "EXPIRED", or_(
            MediaAsset.created_at < text("now() - interval '13 months'"),
            and_(MediaAsset.message_id.is_(None), MediaAsset.provider_id.is_(None), MediaAsset.created_at < utcnow() - timedelta(days=1)),
        )).limit(limit))).all())

    # Broadcasts, read by table so inbox never imports the broadcasts module above it.

    async def broadcast(self, broadcast_id: str):
        """(owner_id, name, waba_id), or None."""
        return (await self.session.execute(text(
            "SELECT owner_id::text, name, waba_id FROM broadcasts WHERE id = :id"), {"id": broadcast_id})).first()

    async def recent_broadcasts(self, waba: str, number: str, limit: int) -> list:
        """(id, owner_id, name, header media ID, header filename, template header format, its sample link), newest first."""
        return list((await self.session.execute(text(
            "SELECT b.id::text, b.owner_id::text, b.name, b.variables->'header'->>'media_id', b.variables->'header'->>'filename', t.components->'header'->>'format', "
            "COALESCE(t.components->'header'->>'sample_url', t.components->'header'->>'example') "
            "FROM broadcasts b LEFT JOIN templates t ON t.id = b.template_id "
            "WHERE b.waba_id = :waba AND b.phone_number_id = :number "
            "ORDER BY b.created_at DESC, b.id DESC LIMIT :limit"), {"waba": waba, "number": number, "limit": limit})).all())

    async def add_asset_once(self, asset: MediaAsset) -> None:
        """Insert it unless a row with its id exists; two readers may race to add the same one."""
        from sqlalchemy.dialects.postgresql import insert
        await self.session.execute(insert(MediaAsset).values(**asset.model_dump()).on_conflict_do_nothing(index_elements=["id"]))

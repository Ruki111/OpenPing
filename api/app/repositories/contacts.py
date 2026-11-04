import re

from sqlalchemy import func, or_, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.contacts import Contact, OptOut, blocks, phone_digits
from app.core.db import lock
from app.models.templates import utcnow
from app.core.whatsapp_connection import active_waba_id

_SORTABLE = {"id": Contact.id, "name": Contact.name}

# Contacts opted out of this WABA's broadcasts. ponytail: all of them, then
# checked against the upload; fine while opt-outs number in the thousands.
_OPTED_OUT_IDS = text("""
    SELECT c.id::text FROM opt_outs o JOIN contacts c ON c.phone_digits = o.phone
    WHERE o.waba_id = :waba AND (o.suppressed OR (:marketing AND o.marketing_stopped))
""")


class ContactRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def commit(self) -> None:
        await self.session.commit()

    async def get(self, contact_id: str) -> Contact | None:
        return await self.session.get(Contact, contact_id)

    async def get_by_phone_digits(self, digits: str) -> Contact:
        return (await self.session.exec(select(Contact).where(Contact.phone_digits == digits))).one()

    async def find_by_phone_digits(self, digits: str) -> Contact | None:
        return (await self.session.exec(select(Contact).where(Contact.phone_digits == digits))).first()

    async def insert_phone_if_absent(self, name: str, phone: dict, created_by: str) -> None:
        await self.session.execute(
            insert(Contact).values(name=name, phone=phone, created_by=created_by).on_conflict_do_nothing()
        )

    async def has_opt_out(self, waba_id: str | None, phone: str, *, marketing: bool = False) -> bool:
        """A suppression (blocks every send), or with marketing=True Meta's marketing stop."""
        flag = OptOut.marketing_stopped if marketing else OptOut.suppressed
        return (
            await self.session.exec(
                select(OptOut.id).where(OptOut.waba_id == waba_id, OptOut.phone == phone, flag)
            )
        ).first() is not None

    async def get_opt_out(self, waba_id: str, phone: str) -> OptOut | None:
        return (await self.session.exec(select(OptOut).where(OptOut.waba_id == waba_id, OptOut.phone == phone))).first()

    def add_opt_out(self, row: OptOut) -> None:
        self.session.add(row)

    async def get_many(self, ids: list[str]) -> list[Contact]:
        return list((await self.session.exec(select(Contact).where(Contact.id.in_(ids)).order_by(Contact.id))).all())

    async def opted_out(self, waba_id: str | None, phones: list[str], *, marketing: bool) -> dict[str, bool]:
        """phone -> suppressed, for phones a send must skip (see model.blocks)."""
        return dict((await self.session.exec(
            select(OptOut.phone, OptOut.suppressed).where(
                OptOut.waba_id == waba_id, OptOut.phone.in_(phones), blocks(marketing))
        )).all())

    async def opted_out_contact_ids(self, waba_id: str | None, *, marketing: bool) -> list[str]:
        return list((await self.session.execute(_OPTED_OUT_IDS, {"waba": waba_id, "marketing": marketing})).scalars().all())

    async def ids_by_phone_digits(self, digits: set[str]) -> dict[str, str]:
        return dict(
            (await self.session.execute(
                select(Contact.phone_digits, Contact.id).where(Contact.phone_digits.in_(digits))
            )).all()
        )

    async def ids_matching(self, q: str, *, limit: int) -> list[str]:
        """Ids of contacts whose name or phone contains `q`, in id order."""
        conditions = [Contact.name.icontains(q, autoescape=True)]
        if digits := re.sub(r"\D", "", q):  # "+91 98765" must find 9198765...
            conditions.append(Contact.phone_digits.contains(digits))
        return list((await self.session.exec(
            select(Contact.id).where(or_(*conditions)).order_by(Contact.id).limit(limit))).all())

    async def search(
        self, q: str | None, sort: str, order: str, offset: int, limit: int
    ) -> tuple[list[Contact], int]:
        query = select(Contact)
        if q:
            like = f"%{q}%"
            query = query.where(
                or_(
                    Contact.name.ilike(like),
                    Contact.phone_digits.ilike(like),
                    Contact.instagram_username.ilike(like),
                    Contact.facebook_user_id.ilike(like),
                )
            )
        total = (
            await self.session.exec(select(func.count()).select_from(query.subquery()))
        ).one()
        sort_column = _SORTABLE.get(sort, Contact.id)
        sort_column = sort_column.asc() if order == "asc" else sort_column.desc()
        rows = (
            await self.session.exec(query.order_by(sort_column).offset(offset).limit(limit))
        ).all()
        return list(rows), total

    async def active_waba_id(self) -> str | None:
        return await active_waba_id(self.session)

    async def consent_flags(self, waba_id: str | None, phones: list[str]) -> dict[str, tuple[bool, bool]]:
        """phone -> (suppressed, marketing_stopped), only for phones with either set."""
        rows = await self.session.exec(
            select(OptOut.phone, OptOut.suppressed, OptOut.marketing_stopped).where(
                OptOut.waba_id == waba_id,
                OptOut.phone.in_(phones),
                or_(OptOut.suppressed, OptOut.marketing_stopped),
            )
        )
        return {phone: (suppressed, stopped) for phone, suppressed, stopped in rows.all()}

    async def lock_consent(self, waba_id: str | None, phone: str) -> None:
        # Same lock as a STOP/START webhook, which reads then writes this row.
        await lock(self.session, "consent", waba_id, phone)

    async def suppress(self, waba_id: str | None, phone: str) -> None:
        await self.session.execute(
            insert(OptOut)
            .values(waba_id=waba_id, phone=phone, source="manual", created_at=utcnow())
            .on_conflict_do_update(
                index_elements=["waba_id", "phone"], set_={"source": "manual", "suppressed": True}
            )
        )

    async def unsuppress(self, waba_id: str | None, phone: str) -> None:
        # Keep the row: its keyword time still outranks a delayed older STOP.
        await self.session.execute(
            update(OptOut)
            .where(OptOut.waba_id == waba_id, OptOut.phone == phone)
            .values(suppressed=False)
        )

    async def insert_new(self, rows: list[dict], created_by: str) -> list[str]:
        """Return IDs of newly inserted numbers; preserve existing contacts and sort inserts to
        prevent concurrent deadlocks."""
        rows = sorted(rows, key=lambda row: phone_digits(row["phone"]))
        result = await self.session.execute(
            insert(Contact)
            .values([{**row, "created_by": created_by} for row in rows])
            .on_conflict_do_nothing(
                # A literal, not a bound parameter: PostgreSQL's generic plan
                # (from the 6th run on) can't match a parameter to the index.
                index_elements=["phone_digits"], index_where=text("phone_digits <> ''")
            )
            .returning(Contact.id)
        )
        return list(result.scalars())

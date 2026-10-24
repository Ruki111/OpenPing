from fastapi import HTTPException, Request, status
from sqlalchemy import func, or_, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import OptOut
from modules.broadcasts.payload_utility import phone_digits
from modules.contacts.model import Contact
from modules.contacts.parser_utility import normalize_phone
from modules.contacts.schema import ContactCreate
from modules.inbox.service import lock
from modules.middlewares import current_user_id
from modules.templates.controller import _active_waba_id
from modules.templates.model import utcnow

_SORTABLE = {"id": Contact.id, "name": Contact.name}


async def list_contacts(
    request: Request,
    session: AsyncSession,
    limit: int = 10,
    offset: int = 0,
    q: str | None = None,
    sort: str = "id",
    order: str = "desc",
) -> dict:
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
        await session.exec(select(func.count()).select_from(query.subquery()))
    ).one()

    sort_column = _SORTABLE.get(sort, Contact.id)
    sort_column = sort_column.asc() if order == "asc" else sort_column.desc()

    rows = (
        await session.exec(query.order_by(sort_column).offset(offset).limit(limit))
    ).all()

    phones = {contact.id: phone_digits(contact.phone) for contact in rows}
    consent = {}
    if rows:
        consent = {
            phone: (suppressed, marketing_stopped)
            for phone, suppressed, marketing_stopped in (
                await session.exec(
                    select(OptOut.phone, OptOut.suppressed, OptOut.marketing_stopped).where(
                        OptOut.waba_id == await _active_waba_id(session),
                        OptOut.phone.in_(list(phones.values())),
                        or_(OptOut.suppressed, OptOut.marketing_stopped),
                    )
                )
            ).all()
        }

    return {
        "contacts": [
            {
                **contact.model_dump(),
                # opted_out: STOP or manual, blocks every send. marketing_stopped: the person
                # stopped marketing in WhatsApp; only they can resume it.
                "opted_out": consent.get(phones[contact.id], (False, False))[0],
                "marketing_stopped": consent.get(phones[contact.id], (False, False))[1],
            }
            for contact in rows
        ],
        "total": total,
    }


async def set_opt_out(
    request: Request, contact_id: int, opted_out: bool, session: AsyncSession
) -> dict:
    """Set WABA-wide phone suppression manually, applying to every list like a STOP reply."""
    contact = await session.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
    phone = phone_digits(contact.phone)
    if not phone:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This contact has no usable phone number",
        )

    waba_id = await _active_waba_id(session)
    # Same lock as a STOP/START webhook, which reads then writes this row.
    await lock(session, "consent", waba_id, phone)
    if opted_out:
        await session.execute(
            insert(OptOut)
            .values(waba_id=waba_id, phone=phone, source="manual", created_at=utcnow())
            .on_conflict_do_update(
                index_elements=["waba_id", "phone"], set_={"source": "manual", "suppressed": True}
            )
        )
    else:
        # Keep the row: its keyword time still outranks a delayed older STOP.
        await session.execute(
            update(OptOut)
            .where(OptOut.waba_id == waba_id, OptOut.phone == phone)
            .values(suppressed=False)
        )
    await session.commit()
    return {"message": "Opted out" if opted_out else "Opted back in", "opted_out": opted_out}


async def insert_new(session: AsyncSession, rows: list[dict], created_by: int) -> list[int]:
    """Return IDs of newly inserted numbers; preserve existing contacts and sort inserts to
    prevent concurrent deadlocks."""
    rows = sorted(rows, key=lambda row: phone_digits(row["phone"]))
    result = await session.execute(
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


async def create_contact(
    request: Request, body: ContactCreate, session: AsyncSession
) -> dict:
    phone = normalize_phone(body.phone.country_code, body.phone.number)
    if phone is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="This isn't a usable phone number"
        )
    created = await insert_new(
        session, [{**body.model_dump(), "phone": phone}], current_user_id(request)
    )
    await session.commit()
    contact = (
        await session.exec(select(Contact).where(Contact.phone_digits == phone_digits(phone)))
    ).one()

    return {
        "message": "Contact created" if created else "Contact already exists",
        "contact": contact.model_dump(),
    }


from fastapi import HTTPException, Request, status

from modules.contacts.parser import normalize_phone
from modules.contacts.schemas import ContactCreate
from modules.contacts.service import ContactService
from modules.middlewares import current_user_id


async def list_contacts(
    service: ContactService,
    limit: int = 10,
    offset: int = 0,
    q: str | None = None,
    sort: str = "id",
    order: str = "desc",
) -> dict:
    contacts, total = await service.list_contacts(q, sort, order, offset, limit)
    return {"contacts": contacts, "total": total}


async def set_opt_out(service: ContactService, contact_id: int, opted_out: bool) -> dict:
    contact = await service.get(contact_id)
    if contact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
    if not await service.set_opt_out(contact, opted_out):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This contact has no usable phone number",
        )
    return {"message": "Opted out" if opted_out else "Opted back in", "opted_out": opted_out}


async def create_contact(request: Request, body: ContactCreate, service: ContactService) -> dict:
    phone = normalize_phone(body.phone.country_code, body.phone.number)
    if phone is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="This isn't a usable phone number"
        )
    contact, created = await service.create(
        {**body.model_dump(), "phone": phone}, current_user_id(request)
    )
    return {
        "message": "Contact created" if created else "Contact already exists",
        "contact": contact.model_dump(),
    }

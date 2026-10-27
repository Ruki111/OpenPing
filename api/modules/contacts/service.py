from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.contacts.model import Contact, phone_digits
from modules.contacts.repository import ContactRepository
from modules.db.session import get_session


class ContactService:
    """No HTTP here, so workers (the upload importer) can use it too."""

    def __init__(self, repo: ContactRepository):
        self.repo = repo

    async def get(self, contact_id: int) -> Contact | None:
        return await self.repo.get(contact_id)

    async def list_contacts(
        self, q: str | None, sort: str, order: str, offset: int, limit: int
    ) -> tuple[list[dict], int]:
        rows, total = await self.repo.search(q, sort, order, offset, limit)
        phones = {contact.id: phone_digits(contact.phone) for contact in rows}
        consent = {}
        if rows:
            consent = await self.repo.consent_flags(
                await self.repo.active_waba_id(), list(phones.values())
            )
        contacts = []
        for contact in rows:
            opted_out, marketing_stopped = consent.get(phones[contact.id], (False, False))
            # opted_out: STOP or manual, blocks every send. marketing_stopped: the person
            # stopped marketing in WhatsApp; only they can resume it.
            contacts.append(
                {**contact.model_dump(), "opted_out": opted_out, "marketing_stopped": marketing_stopped}
            )
        return contacts, total

    async def set_opt_out(self, contact: Contact, opted_out: bool) -> bool:
        """Set WABA-wide phone suppression manually, applying to every list like a STOP reply.
        False when the contact has no usable phone."""
        phone = phone_digits(contact.phone)
        if not phone:
            return False
        waba_id = await self.repo.active_waba_id()
        await self.repo.lock_consent(waba_id, phone)
        if opted_out:
            await self.repo.suppress(waba_id, phone)
        else:
            await self.repo.unsuppress(waba_id, phone)
        await self.repo.commit()
        return True

    async def insert_new(self, rows: list[dict], created_by: int) -> list[int]:
        ids = await self.repo.insert_new(rows, created_by)
        await self.repo.commit()
        return ids

    async def get_many(self, ids: list[int]) -> list[Contact]:
        """Ordered by id."""
        return await self.repo.get_many(ids)

    async def opted_out(self, waba_id: str | None, phones: list[str], *, marketing: bool) -> dict[str, bool]:
        """phone -> True if suppressed, False if only marketing-stopped; phones free to send are absent."""
        return await self.repo.opted_out(waba_id, phones, marketing=marketing)

    async def opted_out_contact_ids(self, waba_id: str | None, *, marketing: bool) -> list[int]:
        return await self.repo.opted_out_contact_ids(waba_id, marketing=marketing)

    async def ids_by_phone_digits(self, digits: set[str]) -> dict[str, int]:
        return await self.repo.ids_by_phone_digits(digits)

    async def get_or_create_by_phone(self, phone: str, name: str, actor: int | None) -> Contact | None:
        """The shared contact for these digits, created under actor if missing (None without one)."""
        contact = await self.repo.find_by_phone_digits(phone)
        if contact is None and actor:
            # Generated phone_digits is the unique identity across ALL contacts.
            await self.repo.insert_phone_if_absent(name, {"country_code": "", "number": phone}, actor)
            contact = await self.repo.find_by_phone_digits(phone)
        return contact

    async def is_suppressed(self, waba_id: str | None, phone: str) -> bool:
        return await self.repo.has_opt_out(waba_id, phone)

    async def marketing_stopped(self, waba_id: str | None, phone: str) -> bool:
        return await self.repo.has_opt_out(waba_id, phone, marketing=True)

    async def create(self, fields: dict, created_by: int) -> tuple[Contact, bool]:
        created = await self.repo.insert_new([fields], created_by)
        await self.repo.commit()
        contact = await self.repo.get_by_phone_digits(phone_digits(fields["phone"]))
        return contact, bool(created)


def get_contact_service(session: AsyncSession = Depends(get_session)) -> ContactService:
    return ContactService(ContactRepository(session))

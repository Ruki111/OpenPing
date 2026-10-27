import re
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, Computed, DateTime, String, UniqueConstraint, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from modules.templates.model import utcnow

# Generated digits match phone_digits(); uq_contacts_phone_digits enforces one shared contact
# per number.
PHONE_DIGITS_SQL = (
    "regexp_replace(coalesce(phone->>'country_code', ''), '\\D', '', 'g')"
    " || regexp_replace(coalesce(phone->>'number', ''), '\\D', '', 'g')"
)


class Contact(SQLModel, table=True):
    __tablename__ = "contacts"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    # {country_code, number} as stored: rows load it as a dict; contacts/schemas.py validates input.
    phone: dict = Field(sa_column=Column(JSONB, nullable=False))
    phone_digits: Optional[str] = Field(
        default=None, sa_column=Column(String, Computed(PHONE_DIGITS_SQL, persisted=True))
    )
    instagram_username: Optional[str] = None
    facebook_user_id: Optional[str] = None
    created_by: int = Field(
        foreign_key="users.id",
        description="The user who added this number first. Contacts are shared.",
    )


def phone_digits(phone: dict | None) -> str:
    """Join country code and national digits without stripping overlapping prefixes. Italian 39x
    and Kazakh 7xx numbers would otherwise be rewritten to other recipients."""
    if not isinstance(phone, dict):
        return ""
    country = re.sub(r"\D", "", str(phone.get("country_code") or ""))
    number = re.sub(r"\D", "", str(phone.get("number") or ""))
    return f"{country}{number}"


class OptOut(SQLModel, table=True):
    """A phone's consent per WABA, so a STOP applies across contact lists. Only suppressed rows block."""

    __tablename__ = "opt_outs"
    __table_args__ = (UniqueConstraint("waba_id", "phone"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    waba_id: Optional[str] = Field(default=None, index=True)
    # Digits only, country code first, as contacts.phone_digits.
    phone: str = Field(index=True)
    # "keyword" (a STOP reply), "manual" (toggled in the contacts list), or "meta" (a row that
    # only holds Meta's marketing preference).
    source: str = "keyword"
    suppressed: bool = True
    # Provider time of the latest STOP/START; a delayed older keyword can't override it.
    keyword_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # Meta's marketing preference (user_preferences webhook, or a 131050 failure): blocks
    # marketing sends only. Separate from `suppressed`, which blocks every send.
    marketing_stopped: bool = False
    # Meta's time for that preference; a delayed older one can't override it.
    marketing_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


def blocks(marketing: bool):
    """Opt-out rows that stop a send: any suppression, plus Meta's marketing stop for marketing."""
    return or_(OptOut.suppressed, OptOut.marketing_stopped) if marketing else OptOut.suppressed

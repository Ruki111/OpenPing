from typing import Optional

from sqlalchemy import Column, Computed, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

# Generated digits match payload.phone_digits; uq_contacts_phone_digits enforces one shared contact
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

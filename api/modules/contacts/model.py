from typing import Optional

from sqlalchemy import Column, Computed, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from modules.user.model import PhoneNumber

# Same digits as payload.phone_digits, computed by PostgreSQL so every writer
# gets them. Unique (uq_contacts_phone_digits in db/session.py): one contact
# per number, shared by every user.
PHONE_DIGITS_SQL = (
    "regexp_replace(coalesce(phone->>'country_code', ''), '\\D', '', 'g')"
    " || regexp_replace(coalesce(phone->>'number', ''), '\\D', '', 'g')"
)


class Contact(SQLModel, table=True):
    __tablename__ = "contacts"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    phone: PhoneNumber = Field(sa_column=Column(JSONB, nullable=False))
    phone_digits: Optional[str] = Field(
        default=None, sa_column=Column(String, Computed(PHONE_DIGITS_SQL, persisted=True))
    )
    instagram_username: Optional[str] = None
    facebook_user_id: Optional[str] = None
    created_by: int = Field(
        foreign_key="users.id",
        description="The user who added this number first. Contacts are shared.",
    )

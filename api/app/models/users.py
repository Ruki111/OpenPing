from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.ids import id_field, ref


class Address(SQLModel):
    country: str
    postal_code: str
    address_line_1: str
    address_line_2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None


class PhoneNumber(SQLModel):
    country_code: str
    number: str


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: str = id_field()
    first_name: str
    last_name: str
    # JSON as stored ({country_code, number} and Address's fields): rows load these as dicts, and
    # the signup schema validates their shape.
    phone: dict = Field(sa_column=Column(JSONB, nullable=False))
    org_name: str
    address: dict = Field(sa_column=Column(JSONB, nullable=False))
    org_website: Optional[str] = None
    # An IANA name like "Asia/Kolkata"; unset until chosen in Settings.
    timezone: Optional[str] = None
    email: str = Field(unique=True, index=True)
    password: str
    email_verified: bool = Field(default=False)
    phone_verified: bool = Field(default=False)
    # A new address waits here until its link is clicked; the sign-in email stays unchanged until then.
    pending_email: Optional[str] = None
    password_changed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )

from typing import Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.ids import id_field, ref


class Address(SQLModel):
    country: str
    postal_code: str
    address_line_1: str
    address_line_2: Optional[str] = None


class PhoneNumber(SQLModel):
    country_code: str
    number: str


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
    email: str = Field(unique=True, index=True)
    password: str
    aws_credentials_id: Optional[str] = ref("aws_credentials", default=None)
    email_verified: bool = Field(default=False)
    phone_verified: bool = Field(default=False)

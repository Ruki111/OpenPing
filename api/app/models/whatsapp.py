from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, String
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, SQLModel

from app.core.security import decrypt_secret, encrypt_secret
from app.models.ids import id_field, ref
from app.models.templates import utcnow


class EncryptedString(TypeDecorator):
    """Encrypted in the database, plain in Python, so reading the database alone doesn't give
    access to the number. Raw SQL sees the encrypted value."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value and encrypt_secret(value)

    def process_result_value(self, value, dialect):
        return value and decrypt_secret(value)


class WhatsAppConnection(SQLModel, table=True):
    """One deployment-wide credentials row; credentials are encrypted in the database."""

    __tablename__ = "whatsapp_connections"

    id: str = id_field()
    waba_id: str
    phone_number_id: str
    access_token: str = Field(sa_column=Column(EncryptedString, nullable=False))
    app_secret: str = Field(sa_column=Column(EncryptedString, nullable=False))
    webhook_verify_token: str
    display_phone_number: Optional[str] = None
    verified_name: Optional[str] = None
    connected_by: Optional[str] = ref("users", default=None)
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )

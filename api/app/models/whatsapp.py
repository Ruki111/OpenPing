from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel

from app.models.ids import id_field, ref
from app.models.templates import utcnow


class WhatsAppConnection(SQLModel, table=True):
    """One deployment-wide credentials row; token is plaintext, so database access grants access
    to the number."""

    __tablename__ = "whatsapp_connections"

    id: str = id_field()
    waba_id: str
    phone_number_id: str
    access_token: str
    app_secret: str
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

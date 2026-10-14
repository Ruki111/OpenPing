from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel

from modules.templates.model import utcnow


class WhatsAppConnection(SQLModel, table=True):
    """The deployment's WhatsApp Cloud API credentials, entered in onboarding.

    One row. The token is stored as given: the user chose plaintext-in-DB for
    now, so treat database access as access to the number.
    """

    __tablename__ = "whatsapp_connections"

    id: Optional[int] = Field(default=None, primary_key=True)
    waba_id: str
    phone_number_id: str
    access_token: str
    app_secret: str
    webhook_verify_token: str
    display_phone_number: Optional[str] = None
    verified_name: Optional[str] = None
    connected_by: Optional[int] = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )

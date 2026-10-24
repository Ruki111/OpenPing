from typing import Optional

from pydantic import field_validator
from sqlmodel import SQLModel


class ConnectionRequest(SQLModel):
    waba_id: str
    phone_number_id: str
    # Secrets never leave the API, so an edit leaves them blank to keep the stored ones.
    access_token: Optional[str] = None
    app_secret: Optional[str] = None
    webhook_verify_token: Optional[str] = None

    @field_validator("waba_id", "phone_number_id", mode="before")
    @classmethod
    def _required(cls, value):
        value = str(value or "").strip()
        if not value:
            raise ValueError("This field is required")
        return value

    @field_validator("waba_id", "phone_number_id")
    @classmethod
    def _numeric(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("Must be the numeric ID shown in the Meta dashboard")
        return value

    @field_validator("access_token", "app_secret", "webhook_verify_token", mode="before")
    @classmethod
    def _blank_is_none(cls, value):
        value = (str(value).strip() if value is not None else "")
        return value or None

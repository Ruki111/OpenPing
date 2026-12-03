from typing import Optional

from pydantic import field_validator
from sqlmodel import SQLModel


class _AccountIds(SQLModel):
    waba_id: str
    phone_number_id: str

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


class EmbeddedSignupRequest(_AccountIds):
    # The code Meta's pop-up returned; single use, and Meta expires it after 5 minutes.
    code: str
    # Becomes the number's two-step verification PIN, or must match the one already set.
    pin: str

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        if not value or len(value) > 2048:
            raise ValueError("Meta returned no signup code. Start the signup again.")
        return value

    @field_validator("pin")
    @classmethod
    def _pin(cls, value: str) -> str:
        # Not isdigit(): it also accepts other scripts' digits, which Meta rejects.
        if len(value) != 6 or not all("0" <= c <= "9" for c in value):
            raise ValueError("The PIN must be 6 digits")
        return value


class ConnectionRequest(_AccountIds):
    # Secrets never leave the API, so an edit leaves them blank to keep the stored ones.
    access_token: Optional[str] = None
    app_secret: Optional[str] = None
    webhook_verify_token: Optional[str] = None

    @field_validator("access_token", "app_secret", "webhook_verify_token", mode="before")
    @classmethod
    def _blank_is_none(cls, value):
        value = (str(value).strip() if value is not None else "")
        return value or None

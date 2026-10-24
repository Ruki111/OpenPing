from typing import Optional

from pydantic import field_validator
from sqlmodel import SQLModel

from modules.auth.security_utility import PASSWORD_MAX_BYTES
from modules.user.model import Address, PhoneNumber


class SignupRequest(SQLModel):
    first_name: str
    last_name: str
    phone: PhoneNumber
    org_name: str
    address: Address
    org_website: Optional[str] = None
    email: str
    password: str

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: str) -> str:
        if len(value.encode()) > PASSWORD_MAX_BYTES:
            raise ValueError(
                f"Password must be at most {PASSWORD_MAX_BYTES} bytes "
                "(non-ASCII characters count for more than one)"
            )
        return value


class LoginRequest(SQLModel):
    email: str
    password: str


class VerifyEmailRequest(SQLModel):
    token: str


class ResendVerificationRequest(SQLModel):
    email: str

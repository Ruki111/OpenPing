import re
from typing import Optional
from zoneinfo import available_timezones

from pydantic import field_validator
from sqlmodel import SQLModel

from app.core import token_scopes
from app.core.security import PASSWORD_MAX_BYTES, PASSWORD_MIN_LENGTH
from app.models.users import Address, PhoneNumber


def _new_password(value: str) -> str:
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Use at least {PASSWORD_MIN_LENGTH} characters")
    if len(value.encode()) > PASSWORD_MAX_BYTES:
        raise ValueError(
            f"Password must be at most {PASSWORD_MAX_BYTES} bytes "
            "(non-ASCII characters count for more than one)"
        )
    return value


class SignupRequest(SQLModel):
    first_name: str
    last_name: str
    phone: PhoneNumber
    org_name: str
    address: Address
    org_website: Optional[str] = None
    email: str
    password: str

    _password = field_validator("password")(_new_password)


_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
# "+91 98765 43210": the country code, a separator, then the number.
_PHONE = re.compile(r"^(\+\d{1,3})[\s.-]+(\d[\d\s.-]*)$")


class UpdateProfileRequest(SQLModel):
    first_name: str
    last_name: str = ""
    email: str
    phone: str

    @field_validator("first_name", "last_name", mode="before")
    @classmethod
    def _name(cls, value):
        return " ".join(str(value or "").split())

    @field_validator("first_name")
    @classmethod
    def _first_name_required(cls, value: str) -> str:
        if not value:
            raise ValueError("Enter your first name")
        if len(value) > 120:
            raise ValueError("Use 120 characters or fewer")
        return value

    @field_validator("last_name")
    @classmethod
    def _last_name_length(cls, value: str) -> str:
        if len(value) > 120:
            raise ValueError("Use 120 characters or fewer")
        return value

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, value):
        value = str(value or "").strip()
        if not _EMAIL.match(value) or len(value) > 254:
            raise ValueError("Enter an email like name@business.com")
        return value

    @field_validator("phone", mode="before")
    @classmethod
    def _phone(cls, value) -> str:
        value = " ".join(str(value or "").split())
        match = _PHONE.match(value)
        digits = re.sub(r"\D", "", value)
        if not match or not 7 <= len(digits) <= 15:
            raise ValueError("Enter a phone number with its country code, like +91 98765 43210")
        return value

    def phone_number(self) -> PhoneNumber:
        code, number = _PHONE.match(self.phone).groups()  # type: ignore[union-attr]
        # Digits only, as signup stores it.
        return PhoneNumber(country_code=code.lstrip("+"), number=number.strip())


# A bare domain or a full address; it only has to look like one.
_WEBSITE = re.compile(r"^(https?://)?[^\s/$.?#]+\.[^\s]{2,}$", re.IGNORECASE)


class UpdateBusinessRequest(SQLModel):
    org_name: str
    org_website: str = ""
    address_line_1: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = ""
    timezone: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def _tidy(cls, value):
        return " ".join(str(value or "").split())

    @field_validator("org_name")
    @classmethod
    def _org_name(cls, value: str) -> str:
        if len(value) < 2:
            raise ValueError("Enter your business name")
        return value

    @field_validator("org_name", "address_line_1", "city", "state", "postal_code", "country")
    @classmethod
    def _length(cls, value: str) -> str:
        if len(value) > 120:
            raise ValueError("Use 120 characters or fewer")
        return value

    @field_validator("org_website")
    @classmethod
    def _website(cls, value: str) -> str:
        if value and (len(value) > 200 or not _WEBSITE.match(value)):
            raise ValueError("Enter a website like yourbusiness.com")
        return value

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str) -> str:
        if value and value not in available_timezones():
            raise ValueError("Choose a time zone from the list")
        return value


class ChangePasswordRequest(SQLModel):
    current_password: str
    new_password: str

    _password = field_validator("new_password")(_new_password)


class LoginRequest(SQLModel):
    email: str
    password: str



class CreateApiTokenRequest(SQLModel):
    name: str
    scopes: list[str]
    # None never expires.
    expires_in_days: Optional[int] = None

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, value) -> str:
        value = " ".join(str(value or "").split())
        if not value or len(value) > 100:
            raise ValueError("Name the token in 1 to 100 characters")
        return value

    @field_validator("scopes")
    @classmethod
    def _scopes(cls, value: list[str]) -> list[str]:
        if unknown := sorted(set(value) - set(token_scopes.KEYS)):
            raise ValueError(f"Unknown scope: {', '.join(unknown)}")
        if not value:
            raise ValueError("Pick at least one scope")
        return [key for key in token_scopes.KEYS if key in value]

    @field_validator("expires_in_days")
    @classmethod
    def _expiry(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and not 1 <= value <= 365:
            raise ValueError("Pick between 1 and 365 days, or no expiry")
        return value

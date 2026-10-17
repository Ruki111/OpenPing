from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import field_validator, model_validator
from sqlmodel import Field, SQLModel

# Deliberately no per-recipient cap here. Meta's messaging limit (1K / 10K /
# 100K unique customers per rolling 24 hours, by tier) is the real ceiling, it
# is per-WABA rather than per-request, and it changes as an account warms up —
# a number hard-coded here would be wrong for most accounts most of the time.
Audience = Literal["all", "selected"]


class BroadcastVariables(SQLModel):
    # {"header": {...}, "body": {...}, "buttons": {...}}; see payload.py.
    variables: dict = Field(default_factory=dict)

    @field_validator("variables")
    @classmethod
    def _validate_variables(cls, value: dict) -> dict:
        for section in ("header", "body", "buttons"):
            fields = value.get(section)
            if fields is None:
                continue
            if not isinstance(fields, dict):
                raise ValueError(f"{section} variables must be an object")
            if any(item is not None and type(item) not in (str, int, float) for item in fields.values()):
                raise ValueError(f"{section} variable values must be text or numbers")
        media_id = (value.get("header") or {}).get("media_id")
        if media_id is not None and str(media_id).strip() and not str(media_id).strip().isdigit():
            raise ValueError("header media_id must be a numeric WhatsApp media ID")
        return value


class BroadcastCreate(BroadcastVariables):
    name: str = Field(min_length=1, max_length=120)
    template_id: int

    audience: Audience = "selected"
    # Ignored when audience is "all". Sending the whole list as ids would be a
    # multi-megabyte request body for an account with 50k contacts.
    contact_ids: list[int] = []

    # Send later instead of now. Must carry a timezone: a naive time would be
    # read as UTC and land hours off for anyone who is not.
    scheduled_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _validate_audience(self) -> "BroadcastCreate":
        if self.audience == "selected" and not self.contact_ids:
            raise ValueError("Select at least one contact, or choose the whole list")
        if self.scheduled_at is not None:
            if self.scheduled_at.tzinfo is None:
                raise ValueError("scheduled_at needs a timezone offset")
            if self.scheduled_at <= datetime.now(timezone.utc):
                raise ValueError("Pick a time in the future, or send now")
        return self


class BroadcastPreview(BroadcastVariables):
    """Render one recipient's message without sending anything."""

    template_id: int
    contact_id: Optional[int] = None


class BroadcastTest(BroadcastVariables):
    """Send the real message to one of your own contacts before the blast.

    A contact rather than a bare number, so `contact.*` variables resolve
    exactly as they will for everyone else.
    """

    template_id: int
    contact_id: int

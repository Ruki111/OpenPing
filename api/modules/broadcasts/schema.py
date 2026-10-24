from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import field_validator, model_validator
from sqlmodel import Field, SQLModel

# Audience size is governed by Meta's account messaging limit, checked separately from request
# validation.


def _check_variables(value: dict) -> dict:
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


class BroadcastVariables(SQLModel):
    # {"header": {...}, "body": {...}, "buttons": {...}}; see payload.py.
    variables: dict = Field(default_factory=dict)

    @field_validator("variables")
    @classmethod
    def _validate_variables(cls, value: dict) -> dict:
        return _check_variables(value)


class BroadcastCreate(BroadcastVariables):
    name: str = Field(min_length=1, max_length=120)
    template_id: int

    # Who to send to: everyone in an upload, or contacts picked by hand (saved
    # as an upload of their own). Exactly one.
    upload_id: Optional[int] = None
    contact_ids: list[int] = []

    # Send later instead of now. Must carry a timezone: a naive time would be
    # read as UTC and land hours off for anyone who is not.
    scheduled_at: Optional[datetime] = None
    # More people than Meta's daily limit has room for: wait, or send what fits and skip the rest.
    on_limit: Literal["wait", "skip"] = "wait"
    # Optional follow-up for whoever hasn't replied 24 hours after sending; see model.Broadcast.
    reminder_template_id: Optional[int] = None
    reminder_variables: dict = Field(default_factory=dict)

    @field_validator("reminder_variables")
    @classmethod
    def _validate_reminder_variables(cls, value: dict) -> dict:
        return _check_variables(value)

    @model_validator(mode="after")
    def _validate_audience(self) -> "BroadcastCreate":
        if (self.upload_id is None) == (not self.contact_ids):
            raise ValueError("Choose an upload, or select at least one contact")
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
    """Send a real test message to a contact so contact.* variables resolve as they do in the
    broadcast."""

    template_id: int
    contact_id: int

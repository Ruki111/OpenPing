from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import model_validator
from sqlmodel import Field

from app.models.ids import Id
from app.utils.message_payload import TemplateVariables

# Audience size is governed by Meta's account messaging limit, checked separately from request
# validation.


class BroadcastCreate(TemplateVariables):
    name: str = Field(min_length=1, max_length=120)
    template_id: Id

    # Who to send to: everyone in an upload, or contacts picked by hand (saved
    # as an upload of their own). Exactly one.
    upload_id: Optional[Id] = None
    # Several files at once: their contacts are merged, and anyone in more than one is sent once.
    upload_ids: list[Id] = Field(default=[], max_length=20)
    contact_ids: list[Id] = []

    # Send later instead of now. Must carry a timezone: a naive time would be
    # read as UTC and land hours off for anyone who is not.
    scheduled_at: Optional[datetime] = None
    # More people than Meta's daily limit has room for: wait, or send what fits and skip the rest.
    on_limit: Literal["wait", "skip"] = "wait"
    # Send once more, 24 hours later, to whoever Meta held back for its marketing limit (131049).
    retry_held_back: bool = False

    @model_validator(mode="after")
    def _validate_audience(self) -> "BroadcastCreate":
        if (self.upload_id is not None) + bool(self.upload_ids) + bool(self.contact_ids) != 1:
            raise ValueError("Choose an upload, or select at least one contact")
        if self.scheduled_at is not None:
            if self.scheduled_at.tzinfo is None:
                raise ValueError("scheduled_at needs a timezone offset")
            if self.scheduled_at <= datetime.now(timezone.utc):
                raise ValueError("Pick a time in the future, or send now")
        return self


class BroadcastPreview(TemplateVariables):
    """Render one recipient's message without sending anything."""

    template_id: Id
    contact_id: Optional[Id] = None


class BroadcastTest(TemplateVariables):
    """Send a real test message to a saved contact (so contact.* variables resolve as they do in
    the broadcast) or to any typed phone number."""

    template_id: Id
    contact_id: Optional[Id] = None
    phone: Optional[str] = Field(default=None, max_length=40)

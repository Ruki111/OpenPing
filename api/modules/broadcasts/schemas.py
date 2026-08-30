from typing import Literal, Optional

from pydantic import model_validator
from sqlmodel import Field, SQLModel

# Deliberately no per-recipient cap here. Meta's messaging limit (1K / 10K /
# 100K unique customers per rolling 24 hours, by tier) is the real ceiling, it
# is per-WABA rather than per-request, and it changes as an account warms up —
# a number hard-coded here would be wrong for most accounts most of the time.
Audience = Literal["all", "selected"]


class BroadcastCreate(SQLModel):
    name: str = Field(min_length=1, max_length=120)
    template_id: int

    audience: Audience = "selected"
    # Ignored when audience is "all". Sending the whole list as ids would be a
    # multi-megabyte request body for an account with 50k contacts.
    contact_ids: list[int] = []

    # {"header": {...}, "body": {...}, "buttons": {...}} — see
    # modules/broadcasts/payload.py for how a value is resolved.
    variables: dict = {}

    @model_validator(mode="after")
    def _validate_audience(self) -> "BroadcastCreate":
        if self.audience == "selected" and not self.contact_ids:
            raise ValueError("Select at least one contact, or choose the whole list")
        return self


class BroadcastPreview(SQLModel):
    """Render one recipient's message without sending anything."""

    template_id: int
    variables: dict = {}
    contact_id: Optional[int] = None

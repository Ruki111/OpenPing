from datetime import datetime

from sqlalchemy import Column, DateTime
from sqlmodel import Field, SQLModel

from app.models.ids import id_field, ref
from app.models.users import utcnow


class UserSession(SQLModel, table=True):
    """One sign-in. Its ID rides in the login cookie, so deleting the row signs that device out."""

    __tablename__ = "user_sessions"

    id: str = id_field()
    user_id: str = ref("users", index=True, ondelete="CASCADE")
    # What Settings shows, worked out from the browser's User-Agent when signing in.
    device: str
    kind: str = "computer"
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))
    last_seen_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))

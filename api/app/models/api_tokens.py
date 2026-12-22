from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.ids import id_field, ref
from app.models.users import utcnow


class ApiToken(SQLModel, table=True):
    """A personal access token: acts as its user from code (the SDK), sent as `Authorization: Bearer`.
    Only the token's SHA-256 is stored, so a database leak can't be replayed."""

    __tablename__ = "api_tokens"

    id: str = id_field()
    user_id: str = ref("users", index=True, ondelete="CASCADE")
    name: str
    token_hash: str = Field(unique=True, index=True)
    # The first characters, so Settings can tell tokens apart without the secret.
    hint: str
    # What it may do: keys from core/token_scopes.py.
    scopes: list = Field(sa_column=Column(JSONB, nullable=False))
    expires_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    last_used_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))

from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from modules.templates.model import utcnow


class FlowWorkflow(SQLModel, table=True):
    __tablename__ = "flow_workflows"

    id: Optional[int] = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="users.id", index=True)
    name: str
    status: str = Field(default="draft", index=True)
    # {"nodes": [...], "edges": [...]} as validated by schemas.FlowGraph.
    # Always read and written whole, never queried by sub-field.
    graph: dict = Field(sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class FlowWait(SQLModel, table=True):
    """A run waiting for a contact's reply. The webhook worker hands that contact's next message to
    the newest unexpired wait instead of starting flows. The run adds and removes its own row."""

    __tablename__ = "flow_waits"
    __table_args__ = (Index("ix_flow_waits_contact", "phone_number_id", "contact_phone", "expires_at"),)

    workflow_id: str = Field(primary_key=True)
    phone_number_id: str
    contact_phone: str
    node_id: str
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class FlowMedia(SQLModel, table=True):
    __tablename__ = "flow_media"

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="users.id", index=True)
    kind: str
    mime: str
    filename: str
    size: int
    # Stickers only: animated WebP may be 500 KB, static 100 KB.
    animated: bool = False
    object_key: str
    # The last upload to Meta, for the number it was made for.
    meta_media_id: str | None = None
    meta_phone_number_id: str | None = None
    meta_uploaded_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))

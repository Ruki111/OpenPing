from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, Integer
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel

from modules.templates.model import utcnow


class Upload(SQLModel, table=True):
    """One file of numbers, read by the browser and sent as rows. Its contacts, and what the file said about each,
    are in Redis until no broadcast needs them (uploads/audience.py).

    See docs/Messaging/upload-based-sending.md.
    """

    __tablename__ = "uploads"

    id: Optional[int] = Field(default=None, primary_key=True)
    file_name: str
    uploaded_by: int = Field(foreign_key="users.id")
    # The file's header row, as the browser read it: what each row's cells are.
    headers: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]"))
    # Our field -> the file's header, as chosen at upload; None = aliases.
    column_mapping: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    # The keys every row's fields can have (the file's other columns, plus
    # "name"): what a template variable can be filled from.
    columns: list = Field(default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]"))
    # IMPORTING, then DONE or FAILED. DONE becomes EXPIRED once its contacts
    # are deleted from Redis (importer.cleanup): it can't be sent to again.
    status: str = "IMPORTING"
    error: Optional[str] = None
    # Rows saved so far, and the numbers of the batches they came in (the
    # worker skips a batch already here, so a repeat counts nothing).
    rows_done: int = 0
    batches_done: list = Field(
        default_factory=list, sa_column=Column(ARRAY(Integer), nullable=False, server_default="{}")
    )
    # How many rows the file has, once the browser has sent them all. DONE
    # when rows_done reaches it.
    rows_total: Optional[int] = None
    invalid_rows: int = 0
    new_contacts: int = 0
    # Distinct contacts in the upload: a number twice in the file counts once.
    contacts: int = 0
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    # Moved by every batch; an IMPORTING upload that stops moving fails.
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )

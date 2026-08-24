import json
from itertools import islice
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile, status
from sqlalchemy import func, or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from modules.contacts.model import Contact
from modules.contacts.parser import (
    SUPPORTED_EXTENSIONS,
    UNSUPPORTED_MESSAGE,
    iter_contact_rows,
    parse_headers,
)
from modules.contacts.schemas import ContactCreate
from modules.middlewares import current_user_id

_BATCH_SIZE = 5000
_SORTABLE = {"id": Contact.id, "name": Contact.name}


def _require_supported(filename: str | None) -> None:
    if Path(filename or "").suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=UNSUPPORTED_MESSAGE,
        )


def _column_mapping(mapping: str | None) -> dict[str, str] | None:
    if not mapping:
        return None

    try:
        parsed = json.loads(mapping)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid mapping",
        ) from error

    # Valid JSON is not enough: a list, or an object with non-string values,
    # parses fine and then dies deep in the parser with an AttributeError.
    if not isinstance(parsed, dict) or not all(
        isinstance(field, str) and (header is None or isinstance(header, str))
        for field, header in parsed.items()
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mapping must be an object of field names to column headers",
        )

    return parsed


async def list_contacts(
    request: Request,
    session: AsyncSession,
    limit: int = 10,
    offset: int = 0,
    q: str | None = None,
    sort: str = "id",
    order: str = "desc",
) -> dict:
    owner_id = current_user_id(request)

    query = select(Contact).where(Contact.owner_id == owner_id)
    if q:
        like = f"%{q}%"
        query = query.where(
            or_(
                Contact.name.ilike(like),
                Contact.phone["number"].astext.ilike(like),
                Contact.instagram_username.ilike(like),
                Contact.facebook_user_id.ilike(like),
            )
        )

    total = (
        await session.exec(select(func.count()).select_from(query.subquery()))
    ).one()

    sort_column = _SORTABLE.get(sort, Contact.id)
    sort_column = sort_column.asc() if order == "asc" else sort_column.desc()

    rows = (
        await session.exec(query.order_by(sort_column).offset(offset).limit(limit))
    ).all()

    return {
        "contacts": [contact.model_dump() for contact in rows],
        "total": total,
    }


async def create_contact(
    request: Request, body: ContactCreate, session: AsyncSession
) -> dict:
    contact = Contact(**body.model_dump(), owner_id=current_user_id(request))
    session.add(contact)
    await session.commit()
    await session.refresh(contact)

    return {
        "message": "Contact created",
        "contact": contact.model_dump(),
    }


async def upload_contacts(
    request: Request,
    file: UploadFile,
    session: AsyncSession,
    mapping: str | None = None,
) -> dict:
    _require_supported(file.filename)
    owner_id = current_user_id(request)
    column_mapping = _column_mapping(mapping)

    await file.seek(0)
    rows = iter_contact_rows(file.file, file.filename or "", column_mapping)
    count = 0

    # One transaction for the whole file. Committing per batch meant a bad row
    # two thirds of the way through returned 400 with the first two thirds
    # already saved, and nothing to stop the obvious retry duplicating them.
    while True:
        try:
            # csv/openpyxl/xlrd are synchronous and CPU-bound; parsed on the
            # event loop, a large upload freezes every other request. Pulled a
            # batch at a time so memory stays bounded either way.
            batch = await run_in_threadpool(lambda: list(islice(rows, _BATCH_SIZE)))
        except ValueError as error:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(error),
            ) from error

        if not batch:
            break

        session.add_all([Contact(**row, owner_id=owner_id) for row in batch])
        await session.flush()
        count += len(batch)

    if count == 0:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid contacts found in file",
        )

    await session.commit()

    return {
        "message": "Contacts created",
        "filename": file.filename,
        "count": count,
    }


async def parse_contact_headers(file: UploadFile) -> dict:
    _require_supported(file.filename)

    await file.seek(0)
    try:
        headers = await run_in_threadpool(
            parse_headers, file.file, file.filename or ""
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    return {"filename": file.filename, "headers": headers}

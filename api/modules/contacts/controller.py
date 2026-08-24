import json
from pathlib import Path

from fastapi import HTTPException, Request, UploadFile, status
from sqlalchemy import func, or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.contacts.model import Contact
from modules.contacts.parser import iter_contact_rows, parse_headers
from modules.contacts.schemas import ContactCreate

_ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls"}
_BATCH_SIZE = 5000
_MAX_LIMIT = 200
_SORTABLE = {"id": Contact.id, "name": Contact.name}


async def list_contacts(
    request: Request,
    session: AsyncSession,
    limit: int = 10,
    offset: int = 0,
    q: str | None = None,
    sort: str = "id",
    order: str = "desc",
) -> dict:
    owner_id_header = request.headers.get("x-user-id")
    if not owner_id_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    owner_id = int(owner_id_header)
    limit = max(1, min(limit, _MAX_LIMIT))
    offset = max(0, offset)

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
    owner_id_header = request.headers.get("x-user-id")
    if not owner_id_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    contact = Contact(**body.model_dump(), owner_id=int(owner_id_header))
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
    extension = Path(file.filename or "").suffix.lower()
    if extension not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only CSV and Excel files are allowed",
        )

    owner_id_header = request.headers.get("x-user-id")
    if not owner_id_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    column_mapping: dict[str, str] | None = None
    if mapping:
        try:
            column_mapping = json.loads(mapping)
        except json.JSONDecodeError as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid mapping",
            ) from error

    await file.seek(0)

    owner_id = int(owner_id_header)
    batch: list[Contact] = []
    count = 0

    # iter_contact_rows is a generator, so header validation (which raises
    # ValueError) runs lazily during iteration — keep it inside the try.
    try:
        for contact_row in iter_contact_rows(
            file.file, file.filename or "", column_mapping
        ):
            batch.append(Contact(**contact_row, owner_id=owner_id))
            if len(batch) >= _BATCH_SIZE:
                session.add_all(batch)
                await session.commit()
                count += len(batch)
                batch.clear()
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    if batch:
        session.add_all(batch)
        await session.commit()
        count += len(batch)

    if count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid contacts found in file",
        )

    return {
        "message": "Contacts created",
        "filename": file.filename,
        "count": count,
    }


async def parse_contact_headers(file: UploadFile) -> dict:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in _ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only CSV and Excel files are allowed",
        )

    content = await file.read()
    try:
        headers = parse_headers(file.filename or "", content)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error

    return {"filename": file.filename, "headers": headers}

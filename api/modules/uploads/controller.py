from fastapi import HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.contacts.parser import check_headers
from modules.middlewares import current_user_id
from modules.uploads import importer
from modules.uploads.model import Upload


class UploadCreate(BaseModel):
    file_name: str = Field(max_length=255)
    headers: list[str] = Field(max_length=500)
    # Our field -> the file's header; None = the built-in aliases.
    mapping: dict[str, str | None] | None = None


class UploadRows(BaseModel):
    # The batch's place in the file: 0 for the first 5,000 rows, then 1, ...
    batch: int = Field(ge=0)
    rows: list[list[str]] = Field(max_length=importer.CHUNK)


class UploadFinish(BaseModel):
    # Every row the browser sent, in all batches.
    rows_total: int = Field(ge=0)


async def create_upload(request: Request, body: UploadCreate, session: AsyncSession) -> dict:
    """Start an upload from the file's header row; its rows follow in batches."""
    # A file that can't be imported at all is refused now, before any row.
    try:
        columns = check_headers(body.headers, body.mapping)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    upload = Upload(
        file_name=body.file_name, uploaded_by=current_user_id(request),
        headers=body.headers, column_mapping=body.mapping, columns=columns,
    )
    session.add(upload)
    await session.commit()
    await session.refresh(upload)
    return {"upload": upload.model_dump()}


async def _own_upload(request: Request, upload_id: int, session: AsyncSession) -> Upload:
    upload = await session.get(Upload, upload_id)
    # Only whoever started an upload sends its rows.
    if upload is None or upload.uploaded_by != current_user_id(request):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    return upload


async def _queue(job: dict) -> None:
    try:
        await importer.publish(job)
    except Exception as error:
        # Not queued: the browser sends the batch again.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not queue the rows; try again"
        ) from error


async def add_rows(request: Request, upload_id: int, body: UploadRows, session: AsyncSession) -> dict:
    """Queue the next batch for the import worker; nothing is written here."""
    upload = await _own_upload(request, upload_id, session)
    if upload.status != "IMPORTING":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"This upload is {upload.status.lower()}")
    await _queue({"upload_id": upload.id, "batch": body.batch, "rows": body.rows})
    return {"queued": len(body.rows)}


async def finish_upload(request: Request, upload_id: int, body: UploadFinish, session: AsyncSession) -> dict:
    """Every row is sent: recorded here, not queued, so it holds however long
    the worker is down. DONE once the worker has saved them all."""
    upload = await _own_upload(request, upload_id, session)
    await importer.set_total(upload.id, body.rows_total)
    await session.refresh(upload)
    return {"upload": upload.model_dump()}


async def list_uploads(session: AsyncSession, limit: int = 20, offset: int = 0) -> dict:
    """Every upload, newest first. Shared by all users, like contacts."""
    rows = (
        await session.exec(select(Upload).order_by(Upload.id.desc()).offset(offset).limit(limit))
    ).all()
    return {"uploads": [row.model_dump() for row in rows]}


async def get_upload(upload_id: int, session: AsyncSession) -> dict:
    upload = await session.get(Upload, upload_id)
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    return {"upload": upload.model_dump()}

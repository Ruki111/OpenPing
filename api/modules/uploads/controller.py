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
    # How many of the file's rows came before these.
    start: int = Field(ge=0)
    rows: list[list[str]] = Field(max_length=importer.CHUNK)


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


async def add_rows(request: Request, upload_id: int, body: UploadRows, session: AsyncSession) -> dict:
    """The next batch of rows. A batch sent again is skipped, so a retry is safe."""
    upload = await _own_upload(request, upload_id, session)
    if upload.status != "IMPORTING":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"This upload is {upload.status.lower()}")
    skip = upload.rows_done - body.start
    if skip < 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Rows are missing: send from row {upload.rows_done}, not {body.start}",
        )
    if skip < len(body.rows):
        await importer.import_rows(upload, body.rows[skip:])
    await session.refresh(upload)
    return {"upload": upload.model_dump()}


async def finish_upload(request: Request, upload_id: int, session: AsyncSession) -> dict:
    """Every row is sent: DONE, or FAILED with a reason."""
    upload = await _own_upload(request, upload_id, session)
    await importer.finish(upload.id)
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

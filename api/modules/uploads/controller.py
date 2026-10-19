import shutil

from fastapi import HTTPException, Request, UploadFile, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.concurrency import run_in_threadpool

from modules.contacts.controller import column_mapping, require_supported
from modules.contacts.parser import check_headers
from modules.middlewares import current_user_id
from modules.uploads import importer
from modules.uploads.model import Upload


async def create_upload(
    request: Request, file: UploadFile, session: AsyncSession, mapping: str | None = None
) -> dict:
    """Save the file and queue its import. Answers at once; poll GET /uploads/{id}."""
    require_supported(file.filename)
    columns = column_mapping(mapping)
    # A file that can't be imported at all is refused now, not minutes later.
    try:
        keys = await run_in_threadpool(check_headers, file.file, file.filename or "", columns)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error

    upload = Upload(
        file_name=file.filename or "", uploaded_by=current_user_id(request), column_mapping=columns, columns=keys
    )
    session.add(upload)
    await session.flush()
    path = importer.file_path(upload.id, upload.file_name)

    def save() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        file.file.seek(0)
        with path.open("wb") as out:
            shutil.copyfileobj(file.file, out, 1024 * 1024)

    try:
        await run_in_threadpool(save)
    except OSError:
        await session.rollback()
        path.unlink(missing_ok=True)
        raise
    await session.commit()
    await session.refresh(upload)
    await importer.publish(upload.id)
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

import logging

from fastapi import HTTPException, Request, status
from pydantic import TypeAdapter, ValidationError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.requests import ClientDisconnect

from modules.contacts.parser import check_headers
from modules.middlewares import current_user_id
from modules.uploads import importer, reader
from modules.uploads.model import Upload

logger = logging.getLogger(__name__)


def _mapping(raw: str | None) -> dict[str, str | None] | None:
    """Our field -> the file's header, sent as JSON in the query; None = the built-in aliases."""
    if not raw:
        return None
    try:
        return TypeAdapter(dict[str, str | None]).validate_json(raw)
    except ValidationError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="mapping must be a JSON object") from error


async def _header(rows) -> list[str]:
    try:
        return await anext(rows)
    except StopAsyncIteration:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The file is empty") from None
    except reader.FileError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error


async def read_headers(request: Request, file_name: str) -> dict:
    """The file's header row, for mapping columns; the rest of the body is not read."""
    rows = reader.rows(request.stream(), file_name)
    try:
        return {"headers": await _header(rows)}
    finally:
        await rows.aclose()


async def create_upload(request: Request, file_name: str, mapping: str | None, session: AsyncSession) -> dict:
    """Read the file as it arrives and queue its rows, CHUNK at a time, for the import worker.
    Answers once every row is queued; the upload is DONE when the worker has saved them."""
    column_mapping = _mapping(mapping)
    rows = reader.rows(request.stream(), file_name)
    headers = await _header(rows)
    try:
        columns = check_headers(headers, column_mapping)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    upload = Upload(
        file_name=file_name, uploaded_by=current_user_id(request),
        headers=headers, column_mapping=column_mapping, columns=columns,
    )
    session.add(upload)
    await session.commit()
    await session.refresh(upload)

    total, number, batch = 0, 0, []
    try:
        async for row in rows:
            batch.append(row)
            if len(batch) == importer.CHUNK:
                await importer.publish({"upload_id": upload.id, "batch": number, "rows": batch})
                total, number, batch = total + len(batch), number + 1, []
        if batch:
            await importer.publish({"upload_id": upload.id, "batch": number, "rows": batch})
            total += len(batch)
    except reader.FileError as error:
        await importer.fail(upload.id, str(error))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    except ClientDisconnect:
        await importer.fail(upload.id, "The upload stopped before the end of the file; upload it again")
        raise
    except Exception as error:
        # RabbitMQ or Redis down partway: the rows already queued are only part of the file.
        logger.exception("Upload %s: could not queue its rows", upload.id)
        await importer.fail(upload.id, "Could not queue the rows; upload the file again")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not queue the rows; try again"
        ) from error
    finally:
        await rows.aclose()
    # Recorded here, not queued, so it holds however long the worker is down.
    await importer.set_total(upload.id, total)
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

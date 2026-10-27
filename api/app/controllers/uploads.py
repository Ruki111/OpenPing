import logging

from fastapi import HTTPException, Request, status
from pydantic import TypeAdapter, ValidationError
from starlette.requests import ClientDisconnect

from app.utils.contact_parser import check_headers
from app.dependencies import current_user_id
from app.workers import upload_importer as importer
from app.utils import upload_reader as reader
from app.services.uploads import UploadService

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


async def create_upload(request: Request, file_name: str, mapping: str | None, service: UploadService) -> dict:
    """Read the file as it arrives and queue its rows, CHUNK at a time, for the import worker.
    Answers once every row is queued; the upload is DONE when the worker has saved them."""
    column_mapping = _mapping(mapping)
    rows = reader.rows(request.stream(), file_name)
    headers = await _header(rows)
    try:
        columns = check_headers(headers, column_mapping)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    upload = await service.create(file_name, current_user_id(request), columns)

    # Each batch carries how to read its rows, so the upload row needn't.
    job = {"upload_id": upload.id, "headers": headers, "mapping": column_mapping}
    total, number, batch = 0, 0, []
    try:
        async for row in rows:
            batch.append(row)
            if len(batch) == importer.CHUNK:
                await importer.publish({**job, "batch": number, "rows": batch})
                total, number, batch = total + len(batch), number + 1, []
        if batch:
            await importer.publish({**job, "batch": number, "rows": batch})
            total += len(batch)
    except reader.FileError as error:
        await importer.fail(upload.id)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error)) from error
    except ClientDisconnect:
        await importer.fail(upload.id)
        raise
    except Exception as error:
        # RabbitMQ or Redis down partway: the rows already queued are only part of the file.
        logger.exception("Upload %s: could not queue its rows", upload.id)
        await importer.fail(upload.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not queue the rows; try again"
        ) from error
    finally:
        await rows.aclose()
    # Recorded here, not queued, so it holds however long the worker is down.
    await importer.set_total(upload.id, total)
    await service.refresh(upload)
    return {"upload": upload.model_dump()}


async def list_uploads(service: UploadService, limit: int = 20, offset: int = 0) -> dict:
    return {"uploads": [row.model_dump() for row in await service.list_uploads(offset, limit)]}


async def get_upload(upload_id: int, service: UploadService) -> dict:
    upload = await service.get(upload_id)
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    return {"upload": upload.model_dump()}

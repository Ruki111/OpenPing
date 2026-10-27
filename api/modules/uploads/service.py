from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.uploads.model import Upload
from modules.uploads.repository import UploadRepository


class UploadService:
    """The API side of uploads; importer.py is the worker side."""

    def __init__(self, repo: UploadRepository):
        self.repo = repo

    async def create(self, file_name: str, uploaded_by: int, columns: list[str]) -> Upload:
        return await self.repo.create(
            Upload(file_name=file_name, uploaded_by=uploaded_by, columns=columns)
        )

    async def get_for_update(self, upload_id: int) -> Upload | None:
        """Row-locked until the caller's transaction ends."""
        return await self.repo.get_for_update(upload_id)

    async def add_uncommitted(self, upload: Upload) -> Upload:
        """Flushed for its id; the caller's transaction commits it."""
        return await self.repo.add_uncommitted(upload)

    async def refresh(self, upload: Upload) -> Upload:
        await self.repo.refresh(upload)
        return upload

    async def list_uploads(self, offset: int, limit: int) -> list[Upload]:
        """Every upload, newest first. Shared by all users, like contacts."""
        return await self.repo.list_uploads(offset, limit)

    async def get(self, upload_id: int) -> Upload | None:
        return await self.repo.get(upload_id)


def get_upload_service(session: AsyncSession = Depends(get_session)) -> UploadService:
    return UploadService(UploadRepository(session))

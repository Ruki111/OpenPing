from fastapi import Request, UploadFile

from modules.middlewares import current_user_id
from modules.templates.schemas import TemplateCreate
from modules.templates.service import TemplateService


async def list_templates(
    service: TemplateService,
    limit: int = 10,
    offset: int = 0,
    template_status: str | None = None,
) -> dict:
    rows, total = await service.list_templates(template_status, offset, limit)
    return {"templates": [row.model_dump() for row in rows], "total": total}


async def upload_media_sample(file: UploadFile, service: TemplateService) -> dict:
    return {"handle": await service.upload_media_sample(file)}


async def create_template(request: Request, body: TemplateCreate, service: TemplateService) -> dict:
    template, submitted = await service.create(body, current_user_id(request))
    return {
        "message": "Template submitted for review" if submitted else "Template saved",
        "submitted_to_meta": submitted,
        "template": template.model_dump(),
    }


async def sync_templates(service: TemplateService) -> dict:
    updated, imported, checked = await service.sync()
    return {
        "message": f"{len(updated)} updated, {len(imported)} imported",
        "checked": checked,
        "updated": [row.model_dump() for row in updated],
        "imported": [row.model_dump() for row in imported],
    }


async def delete_template(template_id: int, service: TemplateService) -> dict:
    deleted = await service.delete(template_id)
    return {"message": "Template deleted" if deleted else "Template is already deleted"}


async def update_template(template_id: int, body: TemplateCreate, service: TemplateService) -> dict:
    template, submitted = await service.update(template_id, body)
    return {
        "message": (
            "Template resubmitted for review — the approved version keeps "
            "sending until Meta finishes reviewing this one"
            if submitted
            else "Template saved"
        ),
        "submitted_to_meta": submitted,
        "template": template.model_dump(),
    }

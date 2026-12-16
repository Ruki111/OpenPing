import logging
from datetime import timedelta

import httpx
from fastapi import Depends, HTTPException, UploadFile, status
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_session
from app.core.settings import settings
from app.utils.message_payload import MEDIA_FORMATS, MissingValue, sample_link
from app.utils.template_payload import (
    from_meta_components,
    without_sample_url,
    merge_media_handles,
    to_meta_components,
    to_stored_components,
)
from app.models.templates import Template, utcnow
from app.repositories.templates import GONE_STATUSES, TemplateRepository
from app.schemas.templates import EDITABLE_STATUSES, TemplateCreate
from app.core import whatsapp_client as whatsapp

logger = logging.getLogger(__name__)

# Backstop against a repeating pagination cursor.
_MAX_SYNC_PAGES = 50
# Graph's catch-all "invalid parameter", which is also what a DELETE for a
# template that no longer exists returns.
_META_INVALID_PARAMETER = 100
# Meta reserves a deleted approved template's name for this long.
_NAME_REUSE_LOCKOUT = timedelta(days=30)

# Meta's per-format sample limits (image 5MB, video 16MB, document 100MB).
_SAMPLE_TYPES = {
    "image/jpeg": 5 * 1024 * 1024,
    "image/png": 5 * 1024 * 1024,
    "video/mp4": 16 * 1024 * 1024,
    "video/3gpp": 16 * 1024 * 1024,
    "application/pdf": 100 * 1024 * 1024,
}


def imported_template(item: dict, waba_id: str | None) -> Template:
    """A local row for a template created outside OpenPing (WhatsApp Manager, another tool)."""
    reason = item.get("rejected_reason")
    mapped = _map_components(item)
    return Template(
        owner_id=None,
        channel="whatsapp",
        name=item.get("name"),
        category=item.get("category") or "UTILITY",
        language=item.get("language") or "en_US",
        components=mapped if mapped is not None else from_meta_components([]),
        status=item.get("status") or "APPROVED",
        meta_template_id=str(item["id"]),
        waba_id=waba_id,
        quality_score=_quality_score(item),
        rejected_reason=None if not reason or reason.upper() == "NONE" else reason,
        status_updated_at=utcnow(),
    )


def _meta_http_error(error: "whatsapp.MetaApiError") -> HTTPException:
    """Map Meta rejection to 400, transport failure to 502; missing code means Graph was never
    reached."""
    return HTTPException(
        status_code=(
            status.HTTP_400_BAD_REQUEST
            if error.code
            else status.HTTP_502_BAD_GATEWAY
        ),
        detail=error.detail,
    )


def _require_meta_configured() -> None:
    """Require credentials before changing Meta-backed rows, even if the current connection is
    unconfigured."""
    if not settings.meta_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "This template exists on Meta, but the WhatsApp Cloud API is "
                "not connected. Finish onboarding to add your WhatsApp credentials."
            ),
        )


def _quality_score(item: dict) -> str | None:
    """Meta returns {"score": "GREEN", "date": ...} from the list endpoint but a
    bare string elsewhere."""
    quality = item.get("quality_score")
    return quality.get("score") if isinstance(quality, dict) else quality


def apply_meta_state(
    template: Template,
    *,
    new_status: str | None = None,
    rejected_reason: str | None = None,
    quality_score: str | None = None,
    category: str | None = None,
    components: dict | None = None,
) -> bool:
    """Apply Meta state consistently for webhooks and sync; return whether the row changed."""
    changed = False

    if new_status and new_status != template.status:
        template.status = new_status
        template.status_updated_at = utcnow()
        changed = True

    # Meta sends "NONE" for a template with nothing wrong with it.
    if rejected_reason is not None:
        normalized = None if rejected_reason.upper() == "NONE" else rejected_reason
        if normalized != template.rejected_reason:
            template.rejected_reason = normalized
            changed = True

    if quality_score is not None and quality_score != template.quality_score:
        template.quality_score = quality_score
        changed = True

    # Meta re-categorizes templates on its own; keep our copy honest.
    if category and category != template.category:
        template.category = category
        changed = True

    # Assign a new dict rather than mutating: a plain JSONB column has no
    # mutation tracking, so an in-place edit would silently never persist.
    if components is not None and components != template.components:
        # A refreshed sample link alone is saved quietly, not reported as an edit.
        changed = changed or without_sample_url(components) != without_sample_url(template.components)
        template.components = components

    if changed:
        template.updated_at = utcnow()
    return changed


async def with_sample_media(template: Template, variables: dict | None, phone_number_id: str | None = None) -> dict:
    """Variables with the template's sample file uploaded as a media ID when none was uploaded.
    Meta refuses to fetch its own signed sample link at send time (error 131053).
    TEMPORARY: depends on Meta's sample link and a media ID that expires in 30 days. Permanent fix:
    keep campaign files in our own storage and re-upload when the ID expires, as flow_media.py does."""
    variables = variables or {}
    header = variables.get("header") or {}
    stored = template.components or {}
    fmt = (stored.get("header") or {}).get("format")
    if fmt not in MEDIA_FORMATS or str(header.get("media_id") or "").strip():
        return variables
    # The stored link is signed and expires; Meta re-signs it on every read.
    if template.meta_template_id:
        try:
            stored = from_meta_components((await whatsapp.get_message_template(template.meta_template_id)).get("components") or [])
        except Exception:
            logger.warning("Could not refresh the sample link of template %s", template.id, exc_info=True)
    link = sample_link(stored) or sample_link(template.components)
    if not link:
        raise MissingValue(f"{MEDIA_FORMATS[fmt]} header needs an uploaded file")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            response = await client.get(link)
            response.raise_for_status()
        mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if mime not in _SAMPLE_TYPES or len(response.content) > _SAMPLE_TYPES[mime]:
            raise ValueError(f"unexpected type {mime!r} or size {len(response.content)}")
        # A media ID works only for the number that uploaded it.
        media_id = await whatsapp.upload_message_media(
            file_name=f"sample.{mime.rsplit('/', 1)[-1]}", file_type=mime, content=response.content,
            phone_number_id=phone_number_id)
    except Exception as error:
        logger.warning("Could not re-upload the sample file of template %s: %s", template.id, error)
        raise MissingValue("The template's sample file could not be sent. Upload the file instead.") from error
    return {**variables, "header": {**header, "media_id": media_id}}


def _map_components(item: dict) -> dict | None:
    """Map one template's components; return None on unsupported input without failing the whole
    sync."""
    try:
        return from_meta_components(item.get("components") or [])
    except Exception:
        logger.exception(
            "Could not map components for template %s (%s)",
            item.get("name"),
            item.get("id"),
        )
        return None


async def _fetch_remote_templates() -> tuple[dict[str, dict], bool]:
    """Return (by_meta_id, walk_completed_cleanly); only a complete walk permits the DELETED
    sweep."""
    remote: dict[str, dict] = {}
    after: str | None = None
    complete = False

    for _ in range(_MAX_SYNC_PAGES):
        try:
            page = await whatsapp.list_message_templates(limit=50, after=after)
        except whatsapp.MetaApiError as error:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=error.detail
            ) from error

        data = page.get("data", [])
        for item in data:
            remote[str(item["id"])] = item

        # Only next reliably signals another page; cursors.after also appears on the last page.
        paging = page.get("paging") or {}
        if not paging.get("next"):
            complete = True
            break
        after = (paging.get("cursors") or {}).get("after")
        if not after:
            complete = True
            break
        if not data:
            # Cursor claims more but the page was empty — do not trust this
            # walk enough to delete anything on the strength of it.
            logger.warning("Meta returned an empty page mid-walk; skipping sweep")
            break
    else:
        logger.warning("Hit the %d-page sync cap", _MAX_SYNC_PAGES)

    return remote, complete


class TemplateService:
    def __init__(self, repo: TemplateRepository):
        self.repo = repo

    async def active_waba_id(self) -> str | None:
        return await self.repo.active_waba_id()

    async def get(self, template_id: str, *, fresh: bool = False) -> Template | None:
        return await (self.repo.get_fresh(template_id) if fresh else self.repo.get(template_id))

    async def find_by_meta_id(self, meta_template_id: str, waba_id: str) -> Template | None:
        template = await self.repo.find_by_meta_id(meta_template_id, waba_id)
        if template is not None and template.waba_id is None:
            # Rows from before waba_id existed; meta_template_id is unique, so importing a
            # second copy would fail forever. Claim the row for the WABA Meta named.
            template.waba_id = waba_id
        return template

    async def stage_change(self, template: Template, waba_id: str | None, field: str) -> None:
        """Add a changed or imported template and tell open dashboards; the caller commits."""
        self.repo.add(template)
        await self.repo.notify_changed(waba_id, field, template)

    async def list_approved(self, waba_id: str | None) -> list[Template]:
        return await self.repo.approved(waba_id)

    async def get_scoped(self, template_id: str, waba_id: str | None) -> Template:
        """Fetch an active-WABA template or 404, hiding templates belonging to other WABAs."""
        template = await self.repo.get(template_id)
        if (
            template is None
            or template.channel != "whatsapp"
            or (template.waba_id is not None and template.waba_id != waba_id)
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Template not found",
            )
        return template

    async def list_templates(
        self, template_status: str | None, offset: int, limit: int
    ) -> tuple[list[Template], int]:
        return await self.repo.list_page(
            await self.repo.active_waba_id(),
            template_status.upper() if template_status else None,
            offset,
            limit,
        )

    async def upload_media_sample(self, file: UploadFile) -> str:
        """Turn a picked file into the handle a media header example requires."""
        _require_meta_configured()
        content_type = (file.content_type or "").lower()
        limit = _SAMPLE_TYPES.get(content_type)
        if limit is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Sample must be a JPEG/PNG image, MP4/3GP video, or PDF.",
            )
        content = await file.read(limit + 1)
        if not content or len(content) > limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Sample must be non-empty and at most {limit // (1024 * 1024)} MB.",
            )
        try:
            return await whatsapp.upload_template_sample(
                file_name=file.filename or "sample",
                file_type=content_type,
                content=content,
            )
        except whatsapp.MetaApiError as error:
            raise _meta_http_error(error) from error

    async def create(self, body: TemplateCreate, owner_id: str) -> tuple[Template, bool]:
        """Returns (template, submitted_to_meta)."""
        waba_id = await self.repo.active_waba_id()

        template = Template(
            owner_id=owner_id,
            channel="whatsapp",
            name=body.name,
            category=body.category,
            language=body.language,
            components=to_stored_components(body),
            # Stamped even for DRAFTs so they land in the right scope the moment a
            # WABA is configured.
            waba_id=waba_id,
        )

        submitted = False
        if settings.meta_configured:
            try:
                response = await whatsapp.create_message_template(
                    name=body.name,
                    language=body.language,
                    category=body.category,
                    components=to_meta_components(body),
                    parameter_format=body.parameter_format,
                    sub_category=body.sub_category,
                    message_send_ttl_seconds=body.message_send_ttl_seconds,
                )
            except whatsapp.MetaApiError as error:
                # Nothing is persisted: a template Meta refused should not sit in
                # our table pretending to be under review.
                logger.warning("Template %s rejected at submission: %s", body.name, error)
                # error.code is absent only when the Graph API was never
                # reached; a timeout is not evidence of a name conflict.
                if error.code and await self.repo.deleted_since(
                    body.name, waba_id, utcnow() - _NAME_REUSE_LOCKOUT
                ):
                    # Append the possible name-lockout explanation; preserve Meta's reason because
                    # other rejection causes exist.
                    detail = dict(error.detail)
                    detail["message"] = (
                        f"{error.message} Note that '{body.name}' was deleted "
                        "within the last 30 days, and Meta reserves a deleted "
                        "template's name for 30 days."
                    )
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT, detail=detail
                    ) from error
                raise _meta_http_error(error) from error

            template.meta_template_id = str(response["id"])
            template.status = response.get("status", "PENDING")
            template.category = response.get("category", body.category)
            template.status_updated_at = utcnow()
            submitted = True
        else:
            # No credentials — keep the design, but do not claim it is in review.
            template.status = "DRAFT"
            logger.info(
                "WhatsApp Cloud API not configured; saved %s as DRAFT", body.name
            )

        self.repo.add(template)
        try:
            await self.repo.notify_changed(waba_id, "created", template)
            await self.repo.commit()
        except Exception:
            await self.repo.rollback()
            # Meta already accepted it, so a failed local write would leave a
            # template upstream that nothing here knows about. Withdraw it.
            if submitted:
                try:
                    await whatsapp.delete_message_template(
                        body.name, template.meta_template_id
                    )
                    logger.warning(
                        "Rolled back Meta template %s after local write failed",
                        template.meta_template_id,
                    )
                except whatsapp.MetaApiError as cleanup_error:
                    logger.error(
                        "Orphaned Meta template %s — local write failed and "
                        "cleanup also failed: %s",
                        template.meta_template_id,
                        cleanup_error,
                    )
            raise

        await self.repo.refresh(template)
        return template, submitted

    async def sync(self) -> tuple[list[Template], list[Template], int]:
        """Reconcile with Meta, repairing missed webhooks and importing templates created outside
        OpenPing. Returns (updated, imported, checked)."""
        waba_id = await self.repo.active_waba_id()
        if not settings.meta_configured:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="WhatsApp Cloud API is not configured",
            )

        # Fetch Meta pages before opening a DB transaction so slow Graph calls cannot exhaust the
        # connection pool.
        remote, walk_complete = await _fetch_remote_templates()

        rows = await self.repo.all_whatsapp(waba_id)
        by_meta_id = {row.meta_template_id: row for row in rows if row.meta_template_id}
        # Adopt matching drafts created in Business Manager; exclude tombstones to avoid
        # resurrecting deleted templates.
        by_name_language = {
            (row.name, row.language): row
            for row in rows
            if row.meta_template_id is None and row.status not in GONE_STATUSES
        }

        updated_rows: list[Template] = []
        imported_rows: list[Template] = []
        refreshed = False  # a sample link re-signed by Meta still needs saving

        for meta_id, item in remote.items():
            mapped = _map_components(item)
            quality = _quality_score(item)

            template = by_meta_id.get(meta_id)
            adopted = False
            if template is None:
                candidate = by_name_language.get((item.get("name"), item.get("language")))
                if candidate is not None:
                    candidate.meta_template_id = meta_id
                    candidate.waba_id = waba_id
                    by_meta_id[meta_id] = candidate
                    template = candidate
                    adopted = True

            if template is not None:
                before = template.components
                changed = apply_meta_state(
                    template,
                    new_status=item.get("status"),
                    rejected_reason=item.get("rejected_reason"),
                    quality_score=quality,
                    category=item.get("category"),
                    components=merge_media_handles(mapped, template.components)
                    if mapped is not None
                    else None,
                )
                if changed or adopted:
                    (imported_rows if adopted else updated_rows).append(template)
                if changed or adopted or template.components is not before:
                    self.repo.add(template)
                    refreshed = True
                continue

            # Unknown locally — created in WhatsApp Manager or by another tool.
            imported = imported_template(item, waba_id)
            self.repo.add(imported)
            imported_rows.append(imported)

        # Sweep only after a trustworthy, nonempty walk; a transient empty response must not
        # mass-delete local templates.
        if walk_complete and remote:
            for template in rows:
                if template.meta_template_id and template.meta_template_id not in remote:
                    if apply_meta_state(template, new_status="DELETED"):
                        self.repo.add(template)
                        updated_rows.append(template)

        if updated_rows or imported_rows:
            await self.repo.notify_changed(waba_id, "sync")
        if updated_rows or imported_rows or refreshed:
            try:
                await self.repo.commit()
            except IntegrityError:
                await self.repo.rollback()
                logger.warning("Concurrent sync collided on meta_template_id")
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Another sync is already running; try again",
                ) from None

            # Refresh expired attributes after commit; SQLModel model_dump otherwise returns empty
            # objects.
            for row in (*updated_rows, *imported_rows):
                await self.repo.refresh(row)

        return updated_rows, imported_rows, len(remote)

    async def delete(self, template_id: str) -> bool:
        """False if it was already deleted."""
        waba_id = await self.repo.active_waba_id()
        template = await self.get_scoped(template_id, waba_id)

        if template.status in GONE_STATUSES:
            return False

        if template.meta_template_id is None:
            # Never submitted, so there is nothing to withdraw and no name held
            # upstream — and therefore nothing for a tombstone to explain later.
            await self.repo.delete(template)
            await self.repo.notify_changed(waba_id, "deleted", template)
            await self.repo.commit()
            return True

        _require_meta_configured()

        try:
            await whatsapp.delete_message_template(
                template.name, template.meta_template_id
            )
        except whatsapp.MetaApiError as error:
            if error.code != _META_INVALID_PARAMETER:
                # Keep the local row until Meta confirms deletion; hiding a live upstream template
                # would lose its UI visibility.
                logger.warning(
                    "Refusing to delete %s locally: Meta said %s", template.name, error
                )
                raise _meta_http_error(error) from error

            # Graph code 100 covers many invalid requests; confirm absence with GET before
            # tombstoning.
            try:
                await whatsapp.get_message_template(template.meta_template_id)
            except whatsapp.MetaApiError:
                logger.info("Template %s was already absent on Meta", template.name)
            else:
                logger.warning(
                    "Meta rejected the delete for %s but the template still exists",
                    template.name,
                )
                raise _meta_http_error(error) from error

        # Keep a tombstone to explain Meta's 30-day name lockout; sync may correct it to
        # PENDING_DELETION.
        apply_meta_state(template, new_status="DELETED")
        self.repo.add(template)
        await self.repo.notify_changed(waba_id, "deleted", template)
        await self.repo.commit()
        return True

    async def update(self, template_id: str, body: TemplateCreate) -> tuple[Template, bool]:
        """Resubmit the full component replacement; name and language are immutable. Returns
        (template, submitted_to_meta)."""
        waba_id = await self.repo.active_waba_id()
        template = await self.get_scoped(template_id, waba_id)

        if template.status not in EDITABLE_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"A {template.status.replace('_', ' ').lower()} template cannot "
                    "be edited. Meta only accepts edits to approved, rejected, and "
                    "paused templates."
                ),
            )

        if body.name != template.name or body.language != template.language:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "A template's name and language are fixed once it exists. "
                    "Save it under a new name instead."
                ),
            )

        if (template.components or {}).get("unsupported"):
            # Meta replaces all components on edit; refuse unsupported components to avoid deleting
            # live buttons the builder cannot rebuild.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This template uses components OpenPing cannot rebuild, so an "
                    "edit here would drop them. Edit it in WhatsApp Manager and "
                    "press Sync."
                ),
            )

        submitted = False
        if template.meta_template_id:
            _require_meta_configured()
            try:
                await whatsapp.update_message_template(
                    template.meta_template_id,
                    components=to_meta_components(body),
                    category=body.category,
                    parameter_format=body.parameter_format,
                    message_send_ttl_seconds=body.message_send_ttl_seconds,
                )
            except whatsapp.MetaApiError as error:
                logger.warning("Edit to template %s rejected: %s", template.name, error)
                raise _meta_http_error(error) from error
            submitted = True
        elif settings.meta_configured:
            # A DRAFT saved before credentials existed. Editing it is the natural
            # moment to finally submit it.
            try:
                response = await whatsapp.create_message_template(
                    name=body.name,
                    language=body.language,
                    category=body.category,
                    components=to_meta_components(body),
                    parameter_format=body.parameter_format,
                    sub_category=body.sub_category,
                    message_send_ttl_seconds=body.message_send_ttl_seconds,
                )
            except whatsapp.MetaApiError as error:
                logger.warning("Draft %s rejected at submission: %s", template.name, error)
                raise _meta_http_error(error) from error
            template.meta_template_id = str(response["id"])
            template.waba_id = waba_id
            submitted = True

        if submitted:
            # Back into review. The previously approved version keeps sending
            # until the edit clears, which is worth saying out loud in the UI.
            template.status = "PENDING"
            template.status_updated_at = utcnow()
            template.rejected_reason = None

        template.category = body.category
        template.components = to_stored_components(body)
        template.updated_at = utcnow()

        self.repo.add(template)
        await self.repo.notify_changed(waba_id, "updated", template)
        await self.repo.commit()
        await self.repo.refresh(template)
        return template, submitted


def get_template_service(session: AsyncSession = Depends(get_session)) -> TemplateService:
    return TemplateService(TemplateRepository(session))

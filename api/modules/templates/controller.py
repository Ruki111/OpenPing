import logging
from datetime import timedelta

from fastapi import HTTPException, Request, UploadFile, status
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings
from modules.middlewares import current_user_id
from modules.templates.meta_payload import (
    from_meta_components,
    merge_media_handles,
    to_meta_components,
    to_stored_components,
)
from modules.templates.model import Template, utcnow
from modules.templates.schemas import EDITABLE_STATUSES, TemplateCreate
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)

# Backstop against a repeating pagination cursor.
_MAX_SYNC_PAGES = 50
# Graph's catch-all "invalid parameter", which is also what a DELETE for a
# template that no longer exists returns.
_META_INVALID_PARAMETER = 100
# Meta reserves a deleted approved template's name for this long.
_NAME_REUSE_LOCKOUT = timedelta(days=30)
# Tombstones: rows kept after deletion so the lockout above can be explained.
_GONE_STATUSES = ("DELETED", "PENDING_DELETION")


def _active_waba_id() -> str | None:
    """The WABA the current request operates on.

    Deployment-wide: the WABA entered during onboarding, mirrored into
    `settings` by modules/whatsapp/connection.py. If connections ever become
    per-tenant, this becomes a per-tenant lookup and every query below
    follows automatically.
    """
    return settings.meta_waba_id or None


def _waba_scope(waba_id: str | None):
    """Rows visible for the active WABA.

    Templates are WABA-scoped, not per-user: a template is an asset of the
    WhatsApp Business Account, its name is unique within that account, and
    anyone sending on it can use it. Rows with a NULL waba_id stay visible —
    those are DRAFTs saved before credentials were configured.
    """
    if waba_id is None:
        return Template.waba_id.is_(None)
    return or_(Template.waba_id == waba_id, Template.waba_id.is_(None))


def _meta_http_error(error: "whatsapp.MetaApiError") -> HTTPException:
    """Meta refused (400) vs. we could not ask it (502).

    `code` is absent only when the Graph API was never reached, which is the
    one case worth retrying unchanged.
    """
    return HTTPException(
        status_code=(
            status.HTTP_400_BAD_REQUEST
            if error.code
            else status.HTTP_502_BAD_GATEWAY
        ),
        detail=error.detail,
    )


def _require_meta_configured() -> None:
    """Guard for a row Meta already knows about.

    `settings.meta_configured` says whether we can talk to Meta, not whether a
    template is local — reading it as the latter meant that with the token
    unset, deleting a live template quietly tombstoned it here while it kept
    sending, and an edit was saved locally for the next sync to discard.
    """
    if not settings.meta_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "This template exists on Meta, but the WhatsApp Cloud API is "
                "not connected. Finish onboarding to add your WhatsApp credentials."
            ),
        )


async def _scoped_template(
    session: AsyncSession, template_id: int, waba_id: str | None
) -> Template:
    """Fetch a template visible to the active WABA, or 404.

    Scoped by WABA, not by owner: a template belonging to another account is
    indistinguishable from one that does not exist.
    """
    template = await session.get(Template, template_id)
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


async def _recently_deleted(
    session: AsyncSession, name: str, waba_id: str | None
) -> bool:
    """Is this name still inside Meta's 30-day reuse lockout?"""
    cutoff = utcnow() - _NAME_REUSE_LOCKOUT
    row = (
        await session.exec(
            select(Template).where(
                Template.name == name,
                Template.status.in_(_GONE_STATUSES),
                # A draft deleted before it was ever submitted never reserved
                # anything upstream, so it must not explain a rejection.
                Template.meta_template_id.is_not(None),
                Template.status_updated_at.is_not(None),
                Template.status_updated_at >= cutoff,
                _waba_scope(waba_id),
            )
        )
    ).first()
    return row is not None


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
    """Fold a Meta-reported state onto a row. Returns True if anything moved.

    Shared by the webhook receiver and the polling sync so both paths converge
    on identical rows regardless of which one observes the change first.
    """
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
        template.components = components
        changed = True

    if changed:
        template.updated_at = utcnow()
    return changed


async def list_templates(
    request: Request,
    session: AsyncSession,
    limit: int = 10,
    offset: int = 0,
    template_status: str | None = None,
) -> dict:
    query = select(Template).where(_waba_scope(_active_waba_id()))
    if template_status:
        query = query.where(Template.status == template_status.upper())
    else:
        # Deleted rows are kept as tombstones for the 30-day name lockout, not
        # because anyone wants to look at them. ?status=DELETED still finds them.
        query = query.where(Template.status.not_in(_GONE_STATUSES))

    total = (
        await session.exec(select(func.count()).select_from(query.subquery()))
    ).one()
    rows = (
        await session.exec(
            query.order_by(Template.id.desc()).offset(offset).limit(limit)
        )
    ).all()

    return {
        "templates": [row.model_dump() for row in rows],
        "total": total,
    }


# Meta's per-format sample limits (image 5MB, video 16MB, document 100MB).
_SAMPLE_TYPES = {
    "image/jpeg": 5 * 1024 * 1024,
    "image/png": 5 * 1024 * 1024,
    "video/mp4": 16 * 1024 * 1024,
    "video/3gpp": 16 * 1024 * 1024,
    "application/pdf": 100 * 1024 * 1024,
}


async def upload_media_sample(file: UploadFile) -> dict:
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
        handle = await whatsapp.upload_template_sample(
            file_name=file.filename or "sample",
            file_type=content_type,
            content=content,
        )
    except whatsapp.MetaApiError as error:
        raise _meta_http_error(error) from error
    return {"handle": handle}


async def create_template(
    request: Request, body: TemplateCreate, session: AsyncSession
) -> dict:
    owner_id = current_user_id(request)
    waba_id = _active_waba_id()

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
            if error.code and await _recently_deleted(session, body.name, waba_id):
                # Added to Meta's reason, never in place of it: the name
                # lockout is the likeliest cause here but not the only one,
                # and overwriting a real rejection would send the user hunting
                # for the wrong problem.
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

    session.add(template)
    try:
        await session.commit()
    except Exception:
        await session.rollback()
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

    await session.refresh(template)

    return {
        "message": "Template submitted for review" if submitted else "Template saved",
        "submitted_to_meta": submitted,
        "template": template.model_dump(),
    }


def _map_components(item: dict) -> dict | None:
    """Map one Meta template's components, or None if it cannot be mapped.

    One exotic template must not take down the whole sync.
    """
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
    """Page Meta's template list. Returns (by_meta_id, walk_completed_cleanly).

    The completion flag gates the DELETED sweep: a truncated walk would
    otherwise mass-mark every local row as deleted upstream.
    """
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

        # `next` is the only reliable "there is more" signal: Graph returns
        # cursors.after on the final page as well, and following it yields an
        # empty page that used to abort the walk and skip the DELETED sweep.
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


async def sync_templates(request: Request, session: AsyncSession) -> dict:
    """Reconcile local rows against Meta, importing anything we do not have.

    The webhook is the primary signal for templates we created; this is the
    repair path for events missed while the service was down, and the only way
    templates created in WhatsApp Manager ever reach us.
    """
    if not settings.meta_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp Cloud API is not configured",
        )

    waba_id = _active_waba_id()

    # Meta first, deliberately. A query opens the transaction and checks a
    # connection out of the pool, and this walk is up to 50 sequential Graph
    # calls at 30s each — holding a connection across it lets a Meta slowdown
    # drain the pool and stall every other request, including the auth
    # middleware's own lookup.
    remote, walk_complete = await _fetch_remote_templates()

    rows = (
        await session.exec(
            select(Template).where(
                Template.channel == "whatsapp",
                _waba_scope(waba_id),
            )
        )
    ).all()
    by_meta_id = {row.meta_template_id: row for row in rows if row.meta_template_id}
    # DRAFTs that were later created in Business Manager: adopt rather than
    # insert a duplicate. Tombstones are excluded — adopting one would
    # resurrect a deleted template instead of importing the live one.
    by_name_language = {
        (row.name, row.language): row
        for row in rows
        if row.meta_template_id is None and row.status not in _GONE_STATUSES
    }

    updated_rows: list[Template] = []
    imported_rows: list[Template] = []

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
                session.add(template)
                (imported_rows if adopted else updated_rows).append(template)
            continue

        # Unknown locally — created in WhatsApp Manager or by another tool.
        reason = item.get("rejected_reason")
        imported = Template(
            owner_id=None,
            channel="whatsapp",
            name=item.get("name"),
            category=item.get("category") or "UTILITY",
            language=item.get("language") or "en_US",
            components=mapped if mapped is not None else from_meta_components([]),
            status=item.get("status") or "APPROVED",
            meta_template_id=meta_id,
            waba_id=waba_id,
            quality_score=quality,
            rejected_reason=None if not reason or reason.upper() == "NONE" else reason,
            status_updated_at=utcnow(),
        )
        session.add(imported)
        imported_rows.append(imported)

    # Only sweep when the walk is trustworthy. An empty `remote` is far more
    # likely to be a transient Meta response than a genuinely empty WABA, and
    # the failure mode — mass false DELETED — is destructive.
    if walk_complete and remote:
        for template in rows:
            if template.meta_template_id and template.meta_template_id not in remote:
                if apply_meta_state(template, new_status="DELETED"):
                    session.add(template)
                    updated_rows.append(template)

    if updated_rows or imported_rows:
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.warning("Concurrent sync collided on meta_template_id")
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another sync is already running; try again",
            ) from None

        # commit() expires every attribute, and model_dump() on a SQLModel
        # table row reads straight off __dict__ — without this the response
        # would carry empty objects. The two lists are disjoint.
        for row in (*updated_rows, *imported_rows):
            await session.refresh(row)

    return {
        "message": f"{len(updated_rows)} updated, {len(imported_rows)} imported",
        "checked": len(remote),
        "updated": [row.model_dump() for row in updated_rows],
        "imported": [row.model_dump() for row in imported_rows],
    }


async def delete_template(
    request: Request, template_id: int, session: AsyncSession
) -> dict:
    waba_id = _active_waba_id()
    template = await _scoped_template(session, template_id, waba_id)

    if template.status in _GONE_STATUSES:
        return {"message": "Template is already deleted"}

    if template.meta_template_id is None:
        # Never submitted, so there is nothing to withdraw and no name held
        # upstream — and therefore nothing for a tombstone to explain later.
        await session.delete(template)
        await session.commit()
        return {"message": "Template deleted"}

    _require_meta_configured()

    try:
        await whatsapp.delete_message_template(
            template.name, template.meta_template_id
        )
    except whatsapp.MetaApiError as error:
        if error.code != _META_INVALID_PARAMETER:
            # Meta is the source of truth. Clearing the row while the template
            # is still live upstream hides a billable template from the only
            # UI that can see it, and no later sync brings it back — the row
            # outlives our uncertainty, not the reverse.
            logger.warning(
                "Refusing to delete %s locally: Meta said %s", template.name, error
            )
            raise _meta_http_error(error) from error

        # 100 is Graph's catch-all invalid-parameter code, which covers both
        # "no such template" and a request Meta simply disliked. Confirm it is
        # really gone rather than tombstoning a template that still exists.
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

    # A tombstone, not a removal. Meta reserves a deleted approved template's
    # name for 30 days, and this row is what lets us explain that rejection
    # instead of passing through a generic Graph error. Sync corrects it to
    # PENDING_DELETION if Meta is still draining in-flight messages.
    apply_meta_state(template, new_status="DELETED")
    session.add(template)
    await session.commit()
    return {"message": "Template deleted"}


async def update_template(
    request: Request, template_id: int, body: TemplateCreate, session: AsyncSession
) -> dict:
    """Resubmit a template with new components.

    Meta replaces the whole `components` array rather than patching it, so the
    payload is built from the full TemplateCreate the builder sends back — the
    same shape as creation, which is also why a name or language change has to
    be refused here rather than silently ignored.
    """
    waba_id = _active_waba_id()
    template = await _scoped_template(session, template_id, waba_id)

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
        # Meta replaces the whole components array on an edit, and this
        # payload is rebuilt from the shapes the builder understands. Anything
        # parked under "unsupported" — a Flow or voice-call button, say — is
        # not in it, so saving would delete those buttons from the live
        # template. Refuse rather than quietly destroy them.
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

    session.add(template)
    await session.commit()
    await session.refresh(template)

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

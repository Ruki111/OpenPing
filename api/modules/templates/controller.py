import logging
from datetime import datetime, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings
from modules.templates.meta_payload import (
    from_meta_components,
    to_meta_components,
    to_stored_components,
)
from modules.templates.model import Template
from modules.templates.schemas import TemplateCreate
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)

_MAX_LIMIT = 200
# Backstop against a repeating pagination cursor.
_MAX_SYNC_PAGES = 50


def _owner_id(request: Request) -> int:
    owner_id_header = request.headers.get("x-user-id")
    if not owner_id_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return int(owner_id_header)


def _active_waba_id() -> str | None:
    """The WABA the current request operates on.

    Global today. When credentials move into the DB (Embedded Signup gives each
    customer their own WABA), this becomes a per-tenant lookup and every query
    below follows automatically.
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


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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
        template.status_updated_at = _utcnow()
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
        template.updated_at = _utcnow()
    return changed


async def list_templates(
    request: Request,
    session: AsyncSession,
    limit: int = 10,
    offset: int = 0,
    template_status: str | None = None,
) -> dict:
    limit = max(1, min(limit, _MAX_LIMIT))
    offset = max(0, offset)

    query = select(Template).where(_waba_scope(_active_waba_id()))
    if template_status:
        query = query.where(Template.status == template_status.upper())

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


async def create_template(
    request: Request, body: TemplateCreate, session: AsyncSession
) -> dict:
    owner_id = _owner_id(request)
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
            )
        except whatsapp.MetaApiError as error:
            # Nothing is persisted: a template Meta refused should not sit in
            # our table pretending to be under review.
            logger.warning("Template %s rejected at submission: %s", body.name, error)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error.detail,
            ) from error

        template.meta_template_id = str(response["id"])
        template.status = response.get("status", "PENDING")
        template.category = response.get("category", body.category)
        template.status_updated_at = _utcnow()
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

        after = page.get("paging", {}).get("cursors", {}).get("after")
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
    # insert a duplicate.
    by_name_language = {
        (row.name, row.language): row for row in rows if row.meta_template_id is None
    }

    remote, walk_complete = await _fetch_remote_templates()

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
                components=mapped,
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
            status_updated_at=_utcnow(),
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
    template = await session.get(Template, template_id)
    # Scoped by WABA, not by owner: a template belonging to another account is
    # indistinguishable from one that does not exist.
    if (
        template is None
        or template.channel != "whatsapp"
        or (template.waba_id is not None and template.waba_id != waba_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Template not found",
        )

    if template.meta_template_id and settings.meta_configured:
        try:
            await whatsapp.delete_message_template(
                template.name, template.meta_template_id
            )
        except whatsapp.MetaApiError as error:
            # A template already gone upstream should still clear locally.
            logger.warning(
                "Could not delete template %s on Meta: %s", template.name, error
            )

    await session.delete(template)
    await session.commit()
    return {"message": "Template deleted"}

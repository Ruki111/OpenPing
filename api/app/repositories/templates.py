import json
from datetime import datetime

from sqlalchemy import func, or_, text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.templates import Template
from app.core.whatsapp_connection import active_waba_id

# Tombstones: rows kept after deletion so Meta's 30-day name lockout can be explained.
GONE_STATUSES = ("DELETED", "PENDING_DELETION")


def waba_scope(waba_id: str | None):
    """Templates are shared within the active WABA; NULL WABA drafts remain visible until
    credentials are configured."""
    if waba_id is None:
        return Template.waba_id.is_(None)
    return or_(Template.waba_id == waba_id, Template.waba_id.is_(None))


class TemplateRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def active_waba_id(self) -> str | None:
        return await active_waba_id(self.session)

    async def get(self, template_id: str) -> Template | None:
        return await self.session.get(Template, template_id)

    async def find_by_meta_id(self, meta_template_id: str, waba_id: str | None) -> Template | None:
        return (await self.session.exec(select(Template).where(
            Template.meta_template_id == meta_template_id, waba_scope(waba_id)))).first()

    async def get_fresh(self, template_id: str) -> Template | None:
        """Reloaded from the database even if this session already holds the row."""
        return (
            await self.session.exec(
                select(Template).where(Template.id == template_id).execution_options(populate_existing=True)
            )
        ).first()

    async def list_page(
        self, waba_id: str | None, template_status: str | None, offset: int, limit: int
    ) -> tuple[list[Template], int]:
        query = select(Template).where(waba_scope(waba_id))
        if template_status:
            query = query.where(Template.status == template_status)
        else:
            # Deleted rows are kept as tombstones for the 30-day name lockout, not
            # because anyone wants to look at them. ?status=DELETED still finds them.
            query = query.where(Template.status.not_in(GONE_STATUSES))
        total = (
            await self.session.exec(select(func.count()).select_from(query.subquery()))
        ).one()
        rows = (
            await self.session.exec(query.order_by(Template.created_at.desc(), Template.id.desc()).offset(offset).limit(limit))
        ).all()
        return list(rows), total

    async def approved(self, waba_id: str | None) -> list[Template]:
        return list((await self.session.exec(select(Template).where(
            Template.channel == "whatsapp", Template.status == "APPROVED", waba_scope(waba_id)))).all())

    async def all_whatsapp(self, waba_id: str | None) -> list[Template]:
        return list(
            (
                await self.session.exec(
                    select(Template).where(Template.channel == "whatsapp", waba_scope(waba_id))
                )
            ).all()
        )

    async def deleted_since(self, name: str, waba_id: str | None, cutoff: datetime) -> bool:
        row = (
            await self.session.exec(
                select(Template).where(
                    Template.name == name,
                    Template.status.in_(GONE_STATUSES),
                    # A draft deleted before it was ever submitted never reserved
                    # anything upstream, so it must not explain a rejection.
                    Template.meta_template_id.is_not(None),
                    Template.status_updated_at.is_not(None),
                    Template.status_updated_at >= cutoff,
                    waba_scope(waba_id),
                )
            )
        ).first()
        return row is not None

    def add(self, template: Template) -> None:
        self.session.add(template)

    async def delete(self, template: Template) -> None:
        await self.session.delete(template)

    async def notify_changed(
        self, waba_id: str | None, field: str, template: Template | None = None
    ) -> None:
        """Tell this WABA's open dashboards to reload. Postgres sends it only on commit."""
        payload = {"waba": waba_id or "", "field": field,
                   "template": template.name if template else "", "status": template.status if template else ""}
        await self.session.execute(
            text("SELECT pg_notify('openping_inbox', :payload)"), {"payload": json.dumps(payload)}
        )

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()

    async def refresh(self, template: Template) -> None:
        await self.session.refresh(template)

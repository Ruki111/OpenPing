from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.inbox.service import inbox_session
from modules.inbox import storage
from modules.inbox.model import Job, Receipt
from modules.inbox.service import stable
from modules.middlewares.context import current_user_id
from modules.middlewares.permissions import require_permissions
from modules.templates.model import utcnow
from modules.user_roles.enums import RolePermission

router = APIRouter(prefix="/webhooks/events", tags=["webhook recovery"])


@router.get("")
@require_permissions(RolePermission.MANAGE_WHATSAPP)
async def events(request: Request, state: str | None = None, cursor: str | None = Query(default=None, max_length=36),
                 limit: int = Query(default=50, ge=1, le=100), session: AsyncSession = Depends(inbox_session)):
    query = select(Receipt)
    if state:
        query = query.where(Receipt.state == state)
    if cursor:
        query = query.where(Receipt.id < cursor)
    rows = (await session.exec(query.order_by(Receipt.id.desc()).limit(limit + 1))).all()
    return {"events": [r.model_dump() for r in rows[:limit]], "next_cursor": rows[limit-1].id if len(rows) > limit else None}


@router.get("/{receipt_id}")
@require_permissions(RolePermission.MANAGE_WHATSAPP)
async def inspect(receipt_id: str, request: Request, session: AsyncSession = Depends(inbox_session)):
    receipt = await session.get(Receipt, receipt_id)
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    body = await storage.archive(receipt_id) if not receipt.archive_expired else None
    if body is None:
        raise HTTPException(410, "Raw archive has expired")
    return {"receipt": receipt.model_dump(), "body_base64": body}


@router.post("/{receipt_id}/replay", status_code=202)
@require_permissions(RolePermission.MANAGE_WHATSAPP)
async def replay(receipt_id: str, request: Request, session: AsyncSession = Depends(inbox_session)):
    receipt = (await session.exec(select(Receipt).where(Receipt.id == receipt_id).with_for_update())).first()
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    if receipt.archive_expired or await storage.archive(receipt_id) is None:
        raise HTTPException(410, "Raw archive has expired")
    receipt.progress, receipt.state = {}, "PENDING"
    receipt.attempts, receipt.replayed_by = 0, current_user_id(request)
    session.add(receipt)
    await session.execute(insert(Job).values(id=stable("job", "replay", receipt_id), kind="replay", reference=receipt_id,
        scope=f"{receipt.waba_id}/{receipt.phone_number_id}", state="PENDING", attempts=0, generation=0, due_at=utcnow()).on_conflict_do_update(
            index_elements=["kind", "reference"], set_={"state": "PENDING", "due_at": utcnow(), "attempts": 0, "generation": Job.generation + 1}))
    await session.commit()
    return {"receipt_id": receipt_id, "state": "PENDING"}

"""Record and remove a run's wait for a contact's reply (flow_waits)."""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.dialects.postgresql import insert
from sqlmodel import delete
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity

from modules.flow_workflow.model import FlowWait
from modules.templates.model import utcnow


@dataclass
class RegisterWaitInput:
    workflow_id: str
    phone_number_id: str
    contact_phone: str
    node_id: str
    timeout_seconds: int


def _engine():
    from modules.db.session import engine
    return engine


@activity.defn
async def register_wait(data: RegisterWaitInput) -> None:
    now = utcnow()
    row = {"workflow_id": data.workflow_id, "phone_number_id": data.phone_number_id, "contact_phone": data.contact_phone,
           "node_id": data.node_id, "expires_at": now + timedelta(seconds=data.timeout_seconds), "created_at": now}
    async with AsyncSession(_engine()) as session:
        # One row per run: a retried activity, or the run's next wait, replaces it.
        await session.execute(insert(FlowWait).values(**row).on_conflict_do_update(index_elements=["workflow_id"], set_=row))
        await session.commit()


@activity.defn
async def clear_wait(workflow_id: str) -> None:
    async with AsyncSession(_engine()) as session:
        await session.execute(delete(FlowWait).where(FlowWait.workflow_id == workflow_id))
        await session.commit()

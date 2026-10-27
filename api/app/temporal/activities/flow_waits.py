"""Record and remove a run's wait for a contact's reply (flow_waits)."""

from dataclasses import dataclass
from datetime import timedelta

from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio import activity

from app.repositories.flows import FlowRepository
from app.models.templates import utcnow


@dataclass
class RegisterWaitInput:
    workflow_id: str
    phone_number_id: str
    contact_phone: str
    node_id: str
    timeout_seconds: int


def _engine():
    from app.core.db import engine
    return engine


@activity.defn
async def register_wait(data: RegisterWaitInput) -> None:
    now = utcnow()
    row = {"workflow_id": data.workflow_id, "phone_number_id": data.phone_number_id, "contact_phone": data.contact_phone,
           "node_id": data.node_id, "expires_at": now + timedelta(seconds=data.timeout_seconds), "created_at": now}
    async with AsyncSession(_engine()) as session:
        await FlowRepository(session).put_wait(row)


@activity.defn
async def clear_wait(workflow_id: str) -> None:
    async with AsyncSession(_engine()) as session:
        await FlowRepository(session).clear_wait(workflow_id)

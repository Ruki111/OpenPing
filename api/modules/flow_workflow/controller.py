from fastapi import HTTPException, Request, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.flow_workflow.model import FlowWorkflow
from modules.flow_workflow.node_catalog_schema import NODE_CATALOG
from modules.flow_workflow.schema import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate
from modules.middlewares import current_user_id
from modules.templates.model import utcnow


def _out(flow: FlowWorkflow) -> dict:
    return {**flow.model_dump(), "problems": FlowGraph.model_validate(flow.graph).problems()}


async def _get_owned(request: Request, session: AsyncSession, flow_id: int) -> FlowWorkflow:
    flow = await session.get(FlowWorkflow, flow_id)
    if flow is None or flow.owner_id != current_user_id(request):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flow not found")
    return flow


def node_catalog() -> dict:
    return {
        node_type: {
            "kind": spec.kind,
            "label": spec.label,
            "outputs": list(spec.outputs),
            "defaults": spec.properties().model_dump(),
        }
        for node_type, spec in NODE_CATALOG.items()
    }


async def list_flows(request: Request, session: AsyncSession) -> list[dict]:
    query = (
        select(FlowWorkflow)
        .where(FlowWorkflow.owner_id == current_user_id(request))
        .order_by(FlowWorkflow.id.desc())
    )
    return [_out(flow) for flow in (await session.exec(query)).all()]


async def get_flow(request: Request, session: AsyncSession, flow_id: int) -> dict:
    return _out(await _get_owned(request, session, flow_id))


async def create_flow(request: Request, body: FlowWorkflowCreate, session: AsyncSession) -> dict:
    flow = FlowWorkflow(owner_id=current_user_id(request), **body.model_dump())
    session.add(flow)
    await session.commit()
    await session.refresh(flow)
    return _out(flow)


async def update_flow(
    request: Request, flow_id: int, body: FlowWorkflowUpdate, session: AsyncSession
) -> dict:
    flow = await _get_owned(request, session, flow_id)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(flow, field, value)

    # Drafts may be half-built; a live flow must be complete.
    problems = FlowGraph.model_validate(flow.graph).problems()
    if flow.status == "live" and problems:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A live flow must be complete: " + "; ".join(p["message"] for p in problems),
        )

    flow.updated_at = utcnow()
    session.add(flow)
    await session.commit()
    await session.refresh(flow)
    return _out(flow)


async def delete_flow(request: Request, flow_id: int, session: AsyncSession) -> None:
    await session.delete(await _get_owned(request, session, flow_id))
    await session.commit()

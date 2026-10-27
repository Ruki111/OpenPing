from fastapi import HTTPException, Request, status
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.flow_workflow.media import media_problems
from modules.flow_workflow.model import FlowWorkflow
from modules.flow_workflow.node_catalog import NODE_CATALOG
from modules.flow_workflow.schemas import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate
from modules.middlewares import current_user_id
from modules.templates.model import utcnow


async def _problems(session: AsyncSession, flow: FlowWorkflow) -> list[dict]:
    return FlowGraph.model_validate(flow.graph).problems() + await media_problems(session, flow.owner_id, flow.graph)


async def _out(session: AsyncSession, flow: FlowWorkflow) -> dict:
    # Read back with today's settings: a step saved before a setting existed gets its default.
    graph = FlowGraph.model_validate(flow.graph).model_dump()
    return {**flow.model_dump(), "graph": graph, "problems": await _problems(session, flow)}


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
            "group": spec.group,
            "window": spec.window,
            "tag": spec.tag,
            # Its ports follow its settings (see CatalogNode.ports); "outputs" are the defaults'.
            "waits": hasattr(spec.properties, "reply_ports"),
            "outputs": list(spec.ports(spec.properties().model_dump())),
            "defaults": spec.properties().model_dump(),
        }
        for node_type, spec in NODE_CATALOG.items()
    }


async def check(request: Request, graph: FlowGraph, session: AsyncSession) -> list[dict]:
    data = graph.model_dump()
    return graph.problems() + await media_problems(session, current_user_id(request), data)


async def list_flows(request: Request, session: AsyncSession) -> list[dict]:
    query = (
        select(FlowWorkflow)
        .where(FlowWorkflow.owner_id == current_user_id(request))
        .order_by(FlowWorkflow.id.desc())
    )
    return [await _out(session, flow) for flow in (await session.exec(query)).all()]


async def get_flow(request: Request, session: AsyncSession, flow_id: int) -> dict:
    return await _out(session, await _get_owned(request, session, flow_id))


async def create_flow(request: Request, body: FlowWorkflowCreate, session: AsyncSession) -> dict:
    flow = FlowWorkflow(owner_id=current_user_id(request), **body.model_dump())
    session.add(flow)
    await session.commit()
    await session.refresh(flow)
    return await _out(session, flow)


async def update_flow(
    request: Request, flow_id: int, body: FlowWorkflowUpdate, session: AsyncSession
) -> dict:
    flow = await _get_owned(request, session, flow_id)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(flow, field, value)

    # Drafts may be half-built; a live flow must be complete.
    problems = await _problems(session, flow)
    if flow.status == "live" and problems:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A live flow must be complete: " + "; ".join(p["message"] for p in problems),
        )

    flow.updated_at = utcnow()
    session.add(flow)
    await session.commit()
    await session.refresh(flow)
    return await _out(session, flow)


async def delete_flow(request: Request, flow_id: int, session: AsyncSession) -> None:
    await session.delete(await _get_owned(request, session, flow_id))
    await session.commit()

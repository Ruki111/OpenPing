from fastapi import APIRouter, Depends, Request, status
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.flow_workflow import controller
from modules.flow_workflow.schemas import FlowWorkflowCreate, FlowWorkflowUpdate

router = APIRouter(prefix="/flows", tags=["flows"])


@router.get("")
async def list_flows(request: Request, session: AsyncSession = Depends(get_session)):
    return await controller.list_flows(request, session)


@router.post("")
async def create_flow(
    request: Request, body: FlowWorkflowCreate, session: AsyncSession = Depends(get_session)
):
    return await controller.create_flow(request, body, session)


# Declared before /{flow_id} so the path isn't parsed as an id.
@router.get("/node-catalog")
async def node_catalog():
    return controller.node_catalog()


@router.get("/{flow_id}")
async def get_flow(request: Request, flow_id: int, session: AsyncSession = Depends(get_session)):
    return await controller.get_flow(request, session, flow_id)


@router.patch("/{flow_id}")
async def update_flow(
    request: Request,
    flow_id: int,
    body: FlowWorkflowUpdate,
    session: AsyncSession = Depends(get_session),
):
    return await controller.update_flow(request, flow_id, body, session)


@router.delete("/{flow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_flow(request: Request, flow_id: int, session: AsyncSession = Depends(get_session)):
    await controller.delete_flow(request, flow_id, session)

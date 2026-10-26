from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.flow_workflow import controller, media, meta_lookup
from modules.flow_workflow.schemas import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate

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


@router.get("/meta/whatsapp-flows")
async def whatsapp_flows(session: AsyncSession = Depends(get_session)):
    return await meta_lookup.whatsapp_flows(session)


@router.get("/meta/catalogs")
async def catalogs(session: AsyncSession = Depends(get_session)):
    return await meta_lookup.catalogs(session)


@router.get("/meta/catalogs/{catalog_id}/products")
async def catalog_products(catalog_id: str, q: str = Query(default="", max_length=100), session: AsyncSession = Depends(get_session)):
    return await meta_lookup.products(session, catalog_id, q)


# Problems for a graph being edited, so the builder shows them as you go.
@router.post("/check")
async def check_graph(request: Request, body: FlowGraph, session: AsyncSession = Depends(get_session)):
    return await controller.check(request, body, session)


@router.get("/media")
async def list_media(
    request: Request, kind: media.MediaKind = Query(), session: AsyncSession = Depends(get_session)
):
    return await media.library(request, kind, session)


# Size is bounded before parsing by InboxUploadGuard.
@router.post("/media", status_code=status.HTTP_201_CREATED)
async def upload_media(
    request: Request,
    kind: media.MediaKind = Query(),
    file: UploadFile = File(),
    session: AsyncSession = Depends(get_session),
):
    return await media.upload(request, kind, file, session)


@router.get("/media/{media_id}/file")
async def media_file(request: Request, media_id: int, session: AsyncSession = Depends(get_session)):
    return await media.file(request, media_id, session)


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

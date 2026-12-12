from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.ids import Id
from app.core.db import get_session
from app.controllers import flows as controller
from app.utils import flow_media as media
from app.schemas.flows import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate
from app.services.flows import FlowService, get_flow_service

router = APIRouter(prefix="/flows", tags=["flows"])


@router.get("")
async def list_flows(request: Request, service: FlowService = Depends(get_flow_service)):
    return await controller.list_flows(request, service)


@router.post("")
async def create_flow(
    request: Request, body: FlowWorkflowCreate, service: FlowService = Depends(get_flow_service)
):
    return await controller.create_flow(request, body, service)


# Declared before /{flow_id} so the path isn't parsed as an id.
@router.get("/node-catalog")
async def node_catalog():
    return controller.node_catalog()


@router.get("/meta/whatsapp-flows")
async def whatsapp_flows(session: AsyncSession = Depends(get_session)):
    return await controller.whatsapp_flows(session)


@router.get("/meta/catalogs")
async def catalogs(session: AsyncSession = Depends(get_session)):
    return await controller.catalogs(session)


@router.get("/meta/catalogs/{catalog_id}/products")
async def catalog_products(catalog_id: str, q: str = Query(default="", max_length=100), session: AsyncSession = Depends(get_session)):
    return await controller.catalog_products(session, catalog_id, q)


# Problems for a graph being edited, so the builder shows them as you go.
@router.post("/check")
async def check_graph(request: Request, body: FlowGraph, service: FlowService = Depends(get_flow_service)):
    return await controller.check(request, body, service)


@router.get("/media")
async def list_media(
    request: Request, kind: media.MediaKind = Query(), service: FlowService = Depends(get_flow_service)
):
    return await controller.media_library(request, kind, service)


# Size is bounded before parsing by UploadGuard.
@router.post("/media", status_code=status.HTTP_201_CREATED)
async def upload_flow_media(
    request: Request,
    kind: media.MediaKind = Query(),
    file: UploadFile = File(),
    service: FlowService = Depends(get_flow_service),
):
    return await controller.upload_media(request, kind, file, service)


@router.get("/media/{media_id}/file")
async def media_file(request: Request, media_id: Id, service: FlowService = Depends(get_flow_service)):
    return await controller.media_file(request, media_id, service)


@router.get("/{flow_id}")
async def get_flow(request: Request, flow_id: Id, service: FlowService = Depends(get_flow_service)):
    return await controller.get_flow(request, service, flow_id)


@router.patch("/{flow_id}")
async def update_flow(
    request: Request,
    flow_id: Id,
    body: FlowWorkflowUpdate,
    service: FlowService = Depends(get_flow_service),
):
    return await controller.update_flow(request, flow_id, body, service)


@router.delete("/{flow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_flow(request: Request, flow_id: Id, service: FlowService = Depends(get_flow_service)):
    await controller.delete_flow(request, flow_id, service)

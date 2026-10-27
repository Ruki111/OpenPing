from fastapi import Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.db.session import get_session
from modules.flow_workflow.media import file_refs
from modules.flow_workflow.model import FlowMedia, FlowWorkflow
from modules.flow_workflow.node_catalog import NODE_CATALOG
from modules.flow_workflow.repository import FlowRepository
from modules.flow_workflow.schemas import FlowGraph, FlowWorkflowCreate, FlowWorkflowUpdate
from modules.templates.model import utcnow


class FlowService:
    def __init__(self, repo: FlowRepository):
        self.repo = repo

    async def media_problems(self, owner_id: int, graph: dict) -> list[dict]:
        """File checks problems() can't do without the database: the file exists, is the owner's and
        is the right kind, and a voice note is OGG."""
        refs = {n["id"]: file_refs(n) for n in graph["nodes"]}
        ids = {media_id for rs in refs.values() for media_id, _ in rs}
        if not ids:
            return []
        found = await self.repo.media_by_ids(ids)
        nodes = {n["id"]: n for n in graph["nodes"]}
        out = []
        for node_id, rs in refs.items():
            node = nodes[node_id]
            label = NODE_CATALOG[node["type"]].label
            for media_id, kind in rs:
                media = found.get(media_id)
                if media is None or media.owner_id != owner_id or media.kind != kind:
                    text = "The chosen file is gone; choose another"
                elif node["properties"].get("voice") and media.mime != "audio/ogg":
                    text = "Voice messages need an OGG (Opus) file"
                else:
                    continue
                out.append({"node_id": node_id, "message": f"{label}: {text[0].lower()}{text[1:]}", "text": text})
        return out

    async def problems(self, flow: FlowWorkflow) -> list[dict]:
        return FlowGraph.model_validate(flow.graph).problems() + await self.media_problems(flow.owner_id, flow.graph)

    async def check(self, owner_id: int, graph: FlowGraph) -> list[dict]:
        return graph.problems() + await self.media_problems(owner_id, graph.model_dump())

    async def get_owned(self, owner_id: int, flow_id: int) -> FlowWorkflow:
        flow = await self.repo.get(flow_id)
        if flow is None or flow.owner_id != owner_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Flow not found")
        return flow

    async def list_owned(self, owner_id: int) -> list[FlowWorkflow]:
        return await self.repo.list_owned(owner_id)

    async def create(self, owner_id: int, body: FlowWorkflowCreate) -> FlowWorkflow:
        return await self.repo.save(FlowWorkflow(owner_id=owner_id, **body.model_dump()))

    async def update(self, owner_id: int, flow_id: int, body: FlowWorkflowUpdate) -> FlowWorkflow:
        flow = await self.get_owned(owner_id, flow_id)
        for field, value in body.model_dump(exclude_none=True).items():
            setattr(flow, field, value)

        # Drafts may be half-built; a live flow must be complete.
        problems = await self.problems(flow)
        if flow.status == "live" and problems:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="A live flow must be complete: " + "; ".join(p["message"] for p in problems),
            )

        flow.updated_at = utcnow()
        return await self.repo.save(flow)

    async def delete(self, owner_id: int, flow_id: int) -> None:
        await self.repo.delete(await self.get_owned(owner_id, flow_id))

    async def save_media(self, media: FlowMedia) -> FlowMedia:
        return await self.repo.save(media)

    async def media_library(self, owner_id: int, kind: str) -> list[FlowMedia]:
        return await self.repo.media_library(owner_id, kind, 100)

    async def owned_media(self, owner_id: int, media_id: int) -> FlowMedia:
        media = await self.repo.get_media(media_id)
        if media is None or media.owner_id != owner_id:
            raise HTTPException(404, "File not found")
        return media


def get_flow_service(session: AsyncSession = Depends(get_session)) -> FlowService:
    return FlowService(FlowRepository(session))

from typing import Literal, Optional

from pydantic import model_validator
from sqlmodel import Field, SQLModel

from modules.flow_workflow.node_catalog import NODE_CATALOG, saved_names_used

FlowStatus = Literal["draft", "live"]


class Position(SQLModel):
    x: float
    y: float


class FlowNode(SQLModel):
    id: str
    type: str
    position: Position
    properties: dict = {}


class FlowEdge(SQLModel):
    id: str
    source: str
    source_port: str = "out"
    target: str


class FlowGraph(SQLModel):
    nodes: list[FlowNode]
    edges: list[FlowEdge] = []

    @model_validator(mode="after")
    def check_graph(self) -> "FlowGraph":
        specs, ports = {}, {}
        for node in self.nodes:
            if node.id in specs:
                raise ValueError(f"duplicate node id {node.id!r}")
            spec = NODE_CATALOG.get(node.type)
            if spec is None:
                raise ValueError(f"unknown node type {node.type!r}")
            node.properties = spec.properties.model_validate(node.properties).model_dump()
            specs[node.id] = spec
            ports[node.id] = spec.ports(node.properties)

        if sum(spec.kind == "trigger" for spec in specs.values()) != 1:
            raise ValueError("a flow needs exactly one trigger node")

        used_ports = set()
        for edge in self.edges:
            if edge.source not in specs or edge.target not in specs:
                raise ValueError(f"edge {edge.id!r} points to a missing node")
            if edge.source_port not in ports[edge.source]:
                raise ValueError(f"edge {edge.id!r} uses unknown port {edge.source_port!r}")
            if specs[edge.target].kind == "trigger":
                raise ValueError("nothing can connect into the trigger")
            if (edge.source, edge.source_port) in used_ports:
                raise ValueError(f"port {edge.source_port!r} of {edge.source!r} is already connected")
            used_ports.add((edge.source, edge.source_port))
        return self

    def problems(self) -> list[dict]:
        """What still blocks this flow from going live; empty means ready."""
        out = []
        for node in self.nodes:
            spec = NODE_CATALOG[node.type]
            for message in spec.properties.model_validate(node.properties).problems():
                # "text" is for the step's own card; "message" names the step for lists.
                out.append({"node_id": node.id, "message": f"{spec.label}: {message}", "text": message[:1].upper() + message[1:]})
        saved = self.saved_answers()
        for node in self.nodes:
            for name in sorted(saved_names_used(node.properties) - saved):
                message = f"no step saves an answer as “{name}”, so {{{{vars.{name}}}}} would always be empty"
                out.append({"node_id": node.id, "message": f"{NODE_CATALOG[node.type].label}: {message}",
                            "text": message[:1].upper() + message[1:]})
        trigger = next(n for n in self.nodes if NODE_CATALOG[n.type].kind == "trigger")
        if not any(edge.source == trigger.id for edge in self.edges):
            out.append({"node_id": trigger.id, "message": "Connect the trigger to a step", "text": "Connect the trigger to a step"})
        return out


    def saved_answers(self) -> set[str]:
        """Names steps in this flow save their answers under ({{vars.<name>}})."""
        return {n.properties["save_as"] for n in self.nodes if n.properties.get("save_as") and (
            n.properties.get("wait_for_reply") or n.properties.get("code_source") == "generate")}


class FlowWorkflowCreate(SQLModel):
    name: str = Field(min_length=1, max_length=120)
    graph: FlowGraph


class FlowWorkflowUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    status: Optional[FlowStatus] = None
    graph: Optional[FlowGraph] = None

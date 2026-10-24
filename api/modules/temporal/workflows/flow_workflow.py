from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from modules.flow_workflow.node_catalog_schema import NODE_CATALOG
    from modules.temporal.activities.send_template_message import (
        SendTemplateMessageInput,
        send_template_message,
    )
    from modules.temporal.activities.trigger_nodes.keyword_trigger import (
        KeywordTriggerInput,
        keyword_trigger,
    )

# Guards against a graph that loops back on itself.
MAX_STEPS = 100
ACTIVITY_OPTIONS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "retry_policy": RetryPolicy(maximum_attempts=3),
}


@dataclass
class FlowWorkflowInput:
    graph: dict  # flow_workflows.graph, already validated by schemas.FlowGraph
    contact_phone: str
    message: str
    source: str
    access_token: str
    phone_number_id: str


@workflow.defn
class FlowWorkflow:
    @workflow.run
    async def run(self, data: FlowWorkflowInput) -> None:
        nodes = {node["id"]: node for node in data.graph["nodes"]}
        next_node = {(e["source"], e["source_port"]): e["target"] for e in data.graph["edges"]}

        node = next(n for n in nodes.values() if NODE_CATALOG[n["type"]].kind == "trigger")
        for _ in range(MAX_STEPS):
            port = await self._run_node(node, data)
            target = next_node.get((node["id"], port)) if port else None
            if target is None:
                return
            node = nodes[target]

    async def _run_node(self, node: dict, data: FlowWorkflowInput) -> str | None:
        """Runs one node's activity and returns the output port to follow, or None to stop."""
        props = node["properties"]
        if node["type"] == "keyword_trigger":
            matched = await workflow.execute_activity(
                keyword_trigger,
                KeywordTriggerInput(
                    message_from_potential_contact_or_contact=data.message,
                    source=data.source,
                    **props,
                ),
                **ACTIVITY_OPTIONS,
            )
            return "out" if matched else None
        if node["type"] == "send_template_message":
            await workflow.execute_activity(
                send_template_message,
                SendTemplateMessageInput(
                    access_token=data.access_token,
                    phone_number_id=data.phone_number_id,
                    to=data.contact_phone,
                    **props,
                ),
                **ACTIVITY_OPTIONS,
            )
            return "out"
        raise ValueError(f"no runner for node type {node['type']!r}")

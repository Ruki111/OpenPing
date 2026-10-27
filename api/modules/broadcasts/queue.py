"""The calls that start and steer broadcast workflows."""

import logging

from temporalio.common import WorkflowIDConflictPolicy

from modules.temporal.client import FLOW_TASK_QUEUE, get_client

logger = logging.getLogger(__name__)


async def start_broadcast(broadcast_id: int, *, resume: bool = False) -> bool:
    """Start the broadcast's workflow; a no-op while it runs, unless resume wakes it. Never raises:
    the worker's sweep starts every unfinished broadcast, so one that missed this still runs."""
    try:
        client = await get_client()
        await client.start_workflow(
            "BroadcastWorkflow", broadcast_id, id=f"broadcast-{broadcast_id}", task_queue=FLOW_TASK_QUEUE,
            id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING, start_signal="resume" if resume else None,
        )
        return True
    except Exception:
        logger.exception("Could not start the workflow for broadcast %s", broadcast_id)
        return False


async def signal_broadcast(broadcast_id: int, signal: str) -> bool:
    """Send pause/cancel to a running broadcast. False if it has no running workflow."""
    try:
        client = await get_client()
        await client.get_workflow_handle(f"broadcast-{broadcast_id}").signal(signal)
        return True
    except Exception:
        logger.warning("Could not signal %s to broadcast %s", signal, broadcast_id, exc_info=True)
        return False

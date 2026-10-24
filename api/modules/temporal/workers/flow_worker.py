import asyncio
import logging
import signal

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.worker import Worker

from modules.analytics import clickhouse
from modules.broadcasts.model import Broadcast
from modules.broadcasts.queue import start_broadcast
from modules.db.session import engine
from modules.temporal.activities.broadcast import ACTIVITIES as BROADCAST_ACTIVITIES
from modules.temporal.activities.send_template_message import send_template_message
from modules.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger
from modules.temporal.client import FLOW_TASK_QUEUE, get_client
from modules.temporal.workflows.broadcast_workflow import BroadcastWorkflow
from modules.temporal.workflows.flow_workflow import FlowWorkflow
from modules.whatsapp.connection import load_into_settings

logger = logging.getLogger(__name__)


async def start_unfinished_broadcasts() -> None:
    """Start any broadcast whose workflow never started (Temporal was down when it was created).
    A no-op for those already running. Paused ones wait for Resume."""
    async with AsyncSession(engine) as session:
        ids = (await session.exec(
            select(Broadcast.id).where(Broadcast.status.in_(("QUEUED", "SENDING", "WAITING")))
        )).all()
    for broadcast_id in ids:
        await start_broadcast(broadcast_id)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    async with AsyncSession(engine) as session:
        await load_into_settings(session, validate_environment=True)
    await clickhouse.init_clickhouse()
    worker = Worker(
        await get_client(),
        task_queue=FLOW_TASK_QUEUE,
        workflows=[FlowWorkflow, BroadcastWorkflow],
        activities=[send_template_message, keyword_trigger, *BROADCAST_ACTIVITIES],
    )
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    # Leaving the block shuts the worker down: running broadcast chunks are cancelled, hand their
    # contacts back, and are retried on the next worker.
    async with worker:
        await start_unfinished_broadcasts()
        await stop.wait()


if __name__ == "__main__":
    asyncio.run(main())

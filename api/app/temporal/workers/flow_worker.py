import asyncio
import logging
import signal
from datetime import timedelta

from sqlmodel.ext.asyncio.session import AsyncSession
from temporalio.worker import Worker

from app.core import clickhouse
from app.repositories.broadcasts import BroadcastRepository
from app.temporal.broadcasts import start_broadcast
from app.core.db import engine
from app.temporal.activities.broadcast import ACTIVITIES as BROADCAST_ACTIVITIES
from app.temporal.activities.flow_waits import clear_wait, last_inbound, register_wait
from app.temporal.activities.one_time_code import one_time_code
from app.temporal.activities.send_session_message import send_session_message
from app.temporal.activities.send_template_message import send_template_message
from app.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger
from app.temporal.client import FLOW_TASK_QUEUE, get_client
from app.temporal.workflows.broadcast_workflow import BroadcastWorkflow
from app.temporal.workflows.flow_workflow import FlowWorkflow
from app.core.whatsapp_connection import load_into_settings
from app.models.templates import utcnow

logger = logging.getLogger(__name__)


# The worker reconnects to Temporal by itself after an outage, so the sweep repeats instead of
# running only at start.
SWEEP_SECONDS = 60


async def start_unfinished_broadcasts() -> None:
    """Start any broadcast whose workflow never started (Temporal was down when it was created or
    resumed). A no-op for those already running. One stuck QUEUED past its start missed its resume
    signal (an operator's Resume, or a reinstated template), so it gets the signal again."""
    async with AsyncSession(engine) as session:
        repo = BroadcastRepository(session)
        ids = await repo.unfinished_ids()
        stuck = set(await repo.stuck_queued_ids(utcnow() - timedelta(seconds=SWEEP_SECONDS)))
    for broadcast_id in ids:
        if not await start_broadcast(broadcast_id, resume=broadcast_id in stuck):
            return  # Temporal is still down: try them all again next sweep


async def sweep_forever() -> None:
    # ponytail: one start call per unfinished broadcast per sweep; list open workflows instead if
    # thousands sit scheduled at once.
    while True:
        try:
            await start_unfinished_broadcasts()
        except Exception:
            logger.exception("Broadcast sweep failed")
        await asyncio.sleep(SWEEP_SECONDS)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    async with AsyncSession(engine) as session:
        await load_into_settings(session, validate_environment=True)
    await clickhouse.init_clickhouse()
    worker = Worker(
        await get_client(),
        task_queue=FLOW_TASK_QUEUE,
        workflows=[FlowWorkflow, BroadcastWorkflow],
        activities=[send_template_message, send_session_message, keyword_trigger, register_wait, clear_wait, last_inbound, one_time_code,
                    *BROADCAST_ACTIVITIES],
    )
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    # Leaving the block shuts the worker down: running broadcast chunks are cancelled, hand their
    # contacts back, and are retried on the next worker.
    async with worker:
        sweep = asyncio.create_task(sweep_forever())
        await stop.wait()
        sweep.cancel()


if __name__ == "__main__":
    asyncio.run(main())

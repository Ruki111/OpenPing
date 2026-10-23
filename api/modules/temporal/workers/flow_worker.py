import asyncio

from temporalio.worker import Worker

from modules.temporal.activities.send_template_message import send_template_message
from modules.temporal.activities.trigger_nodes.keyword_trigger import keyword_trigger
from modules.temporal.client import FLOW_TASK_QUEUE, get_client
from modules.temporal.workflows.flow_workflow import FlowWorkflow


async def main() -> None:
    worker = Worker(
        await get_client(),
        task_queue=FLOW_TASK_QUEUE,
        workflows=[FlowWorkflow],
        activities=[send_template_message, keyword_trigger],
    )
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())

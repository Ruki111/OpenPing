from temporalio.client import Client

from modules.environment_variable_settings import settings

FLOW_TASK_QUEUE = "flow"

_client: Client | None = None


async def get_client() -> Client:
    global _client
    if _client is None:
        _client = await Client.connect(settings.temporal_address)
    return _client

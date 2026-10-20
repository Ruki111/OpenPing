"""The import worker, in its own process so saving uploads doesn't load the
API: python worker.py. Run as many as you like; each takes one batch at a time.

The other workers (broadcasts, inbox, webhooks) still run inside the API
process: they read the WhatsApp connection the API keeps in memory.
"""

import asyncio
import logging

from modules.db import init_db
from modules.uploads import importer


async def main() -> None:
    await init_db()
    await importer.run_forever()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(main())

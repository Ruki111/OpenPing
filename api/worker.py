"""Run upload imports separately: python worker.py. Broadcast/inbox/webhook workers stay in the
API process to share its connection state."""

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

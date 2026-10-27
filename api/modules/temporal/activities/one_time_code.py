"""A fresh one-time password for a template step. An activity, not the workflow's own random
numbers: those are deterministic and seeded from the run's history, so a code made there could be
worked out. Temporal records the result, so a replay sends the same code."""

import secrets

from temporalio import activity


@activity.defn
async def one_time_code(length: int) -> str:
    return "".join(secrets.choice("0123456789") for _ in range(length))

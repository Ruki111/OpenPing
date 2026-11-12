"""The broadcast workflow's side effects. Thin wrappers: the sending logic lives in broadcasts/sender.py."""

import asyncio
from dataclasses import dataclass

from temporalio import activity

from app.workers import broadcast_sender as sender
from app.core.db import load_models

# The worker process imports no other models: a broadcast's foreign keys (users) need every
# table registered.
load_models()


@dataclass
class Allowance:
    decision: str  # "ok" | "wait" | "over"
    budget: int | None = None  # contacts that may still be sent; None: no cap


@dataclass
class Chunk:
    outcome: str  # "more" | "done" | "busy" | "throttled" | "account" | "paused" | "cancelled"
    counted: int = 0  # sends Meta may count against the daily limit
    reason: str | None = None  # why an "account" outcome paused, shown on the broadcast
    code: int | None = None  # Meta's error code behind an "account" outcome


@dataclass
class HeldBack:
    wait: float  # seconds before sending again; 0: contacts are queued now
    reason: str | None = None  # shown as WAITING while it waits; None leaves the status alone


@activity.defn
async def broadcast_due_in(broadcast_id: str) -> float:
    return await sender.due_in(broadcast_id)


@activity.defn
async def broadcast_prepare(broadcast_id: str) -> str | None:
    return await sender.prepare(broadcast_id)


@activity.defn
async def broadcast_check_allowance(broadcast_id: str) -> Allowance:
    return Allowance(*await sender.check_allowance(broadcast_id))


async def _beat() -> None:
    while True:
        activity.heartbeat()
        await asyncio.sleep(10)


@activity.defn
async def broadcast_send_chunk(broadcast_id: str, budget: int | None) -> Chunk:
    # Heartbeats let Temporal notice a dead worker in seconds and deliver cancellation on shutdown.
    beat = asyncio.create_task(_beat())
    try:
        return Chunk(*await sender.send_chunk(broadcast_id, budget))
    finally:
        beat.cancel()


@activity.defn
async def broadcast_save_status(broadcast_id: str, status: str, reason: str | None = None,
                                wait: float | None = None, code: int | None = None) -> None:
    await sender.save_status(broadcast_id, status, reason, wait, code)


@activity.defn
async def broadcast_held_back(broadcast_id: str) -> HeldBack | None:
    return HeldBack(*held) if (held := await sender.held_back(broadcast_id)) else None


@activity.defn
async def broadcast_fail_template_paused(broadcast_id: str, reason: str) -> bool:
    return await sender.fail_template_paused(broadcast_id, reason)


@activity.defn
async def broadcast_complete(broadcast_id: str) -> None:
    await sender.complete(broadcast_id)


ACTIVITIES = [broadcast_due_in, broadcast_prepare, broadcast_check_allowance, broadcast_send_chunk,
              broadcast_save_status, broadcast_held_back, broadcast_fail_template_paused, broadcast_complete]

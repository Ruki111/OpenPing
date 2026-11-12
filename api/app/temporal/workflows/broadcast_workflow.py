"""One workflow per broadcast: it owns the schedule, the send loop, backoffs, pause/resume/cancel and
completion. Postgres only mirrors its status for the UI and keeps per-contact progress, which makes a
retried chunk safe."""

import asyncio
from contextlib import suppress
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from app.temporal.activities.broadcast import (
        Allowance,
        Chunk,
        HeldBack,
        broadcast_check_allowance,
        broadcast_complete,
        broadcast_due_in,
        broadcast_fail_template_paused,
        broadcast_held_back,
        broadcast_prepare,
        broadcast_save_status,
        broadcast_send_chunk,
    )

THROTTLE_BACKOFF = 120
ALLOWANCE_RECHECK = 3600
BUSY_RETRY = 1
# Behind another broadcast the number can be held for hours; an inbox reply holds it for a moment.
BUSY_MAX = 30
# Roughly 10 minutes of backoff before an outage (ClickHouse, Redis, Postgres) fails the broadcast.
RETRY = RetryPolicy(maximum_interval=timedelta(minutes=1), maximum_attempts=15)
FAILED_REASON = "The send stopped part way through. Nobody was messaged twice — press Resume to continue."
OVER_LIMIT_REASON = ("More recipients than Meta's daily limit for this number allows. Split the list or wait "
                     "for a higher limit, then press Resume.")
# For histories recorded before chunks carried their own reason.
ACCOUNT_REASON = ("Meta refused the send: the account or the template has a problem (for example, the "
                  "template was paused). Fix it in Meta, then press Resume.")
# Meta lifts a template pause (132015) after 3 or 6 hours, so by 12 the reinstatement isn't coming.
TEMPLATE_PAUSE_LIMIT = 12 * 3600
TEMPLATE_PAUSE_REASON = "Meta didn't reinstate the template within 12 hours. Create the broadcast again."


@workflow.defn
class BroadcastWorkflow:
    def __init__(self) -> None:
        self.paused = self.cancelled = self.woken = self.template_paused = False

    @workflow.signal
    def pause(self) -> None:
        self.paused, self.template_paused = True, False

    @workflow.signal
    def resume(self) -> None:
        self.paused, self.woken, self.template_paused = False, True, False

    @workflow.signal
    def cancel(self) -> None:
        self.cancelled = True

    @workflow.run
    async def run(self, broadcast_id: str) -> None:
        self.id = broadcast_id
        try:
            await self._run()
        except ActivityError as error:
            workflow.logger.error("Broadcast %s failed: %s", broadcast_id, error.cause or error)
            await self._save("FAILED", FAILED_REASON)

    async def _run(self) -> None:
        # Re-read after each timer: the start time can change while it waits.
        while (due := await self._act(broadcast_due_in, self.id)) > 0 and not self.paused:
            if await self._wait(due):
                return await self._save("CANCELLED")

        while not self.cancelled:
            self.woken = False
            if self.paused:
                try:
                    await workflow.wait_condition(lambda: not self.paused or self.cancelled,
                                                  timeout=TEMPLATE_PAUSE_LIMIT if self.template_paused else None)
                except asyncio.TimeoutError:
                    if self.template_paused and await self._act(
                            broadcast_fail_template_paused, self.id, TEMPLATE_PAUSE_REASON):
                        return
                    # An operator's pause, Resume or cancel reached the row first; wait for its signal.
                    self.template_paused = False
                continue
            # Every (re)start: the template, connection or audience may have changed meanwhile.
            if problem := await self._act(broadcast_prepare, self.id):
                return await self._save("FAILED", problem)
            allowance: Allowance = await self._act(broadcast_check_allowance, self.id)
            if allowance.decision == "over":
                await self._pause(OVER_LIMIT_REASON)
                continue
            if allowance.decision == "wait":
                await self._save("WAITING", "Waiting for Meta's daily limit", ALLOWANCE_RECHECK)
                await self._wait(ALLOWANCE_RECHECK)
                continue

            budget, busy = allowance.budget, 0
            await self._save("SENDING")
            # A resume (even one that lands with a pause inside the same chunk) goes back through
            # validation, which also writes SENDING over the QUEUED the resume endpoint set.
            while not (self.paused or self.cancelled or self.woken):
                chunk: Chunk = await self._act(
                    broadcast_send_chunk, self.id, budget,
                    start_to_close_timeout=timedelta(minutes=10), heartbeat_timeout=timedelta(seconds=30),
                )
                if budget is not None:
                    budget -= chunk.counted
                busy = min(busy + 1, 6) if chunk.outcome == "busy" else 0  # 2 ** 5 already passes BUSY_MAX
                if chunk.outcome == "done":
                    held: HeldBack | None = await self._act(broadcast_held_back, self.id)
                    if held is None:
                        return await self._act(broadcast_complete, self.id)
                    if held.reason:
                        await self._save("WAITING", held.reason, held.wait)
                    if held.wait:
                        await self._wait(held.wait)
                    # Back through prepare and the daily limit, which send the queued contacts.
                    break
                if chunk.outcome == "account":
                    await self._pause(chunk.reason or ACCOUNT_REASON, chunk.code)
                elif chunk.outcome == "paused" and not self.woken:
                    # Woken: a Resume arrived after the chunk read PAUSED from the row.
                    self.paused = True
                elif chunk.outcome == "cancelled":
                    self.cancelled = True
                elif chunk.outcome == "throttled":
                    await self._save("WAITING", "Meta rate-limited the send", THROTTLE_BACKOFF)
                    await self._wait(THROTTLE_BACKOFF)
                    break
                elif chunk.outcome == "busy":
                    # Not _wait: it would clear woken and drop a Resume that arrived during the chunk.
                    with suppress(asyncio.TimeoutError):
                        await workflow.wait_condition(lambda: self.paused or self.cancelled or self.woken,
                                                      timeout=min(BUSY_RETRY * 2 ** (busy - 1), BUSY_MAX))
                # Not while stopping: a fresh run would forget the pause or cancel.
                if not (self.paused or self.cancelled) and workflow.info().is_continue_as_new_suggested():
                    workflow.continue_as_new(self.id)
        await self._save("CANCELLED")

    async def _pause(self, reason: str, code: int | None = None) -> None:
        """Pause on the workflow's own decision. An operator's pause is already on the row: writing
        it again could land after their Resume and undo it."""
        # An operator's pause that landed during the chunk stays theirs: save_status keeps their row.
        self.paused, self.template_paused = True, code == 132015 and not self.paused
        await self._save("PAUSED", reason, code=code)

    async def _wait(self, seconds: float) -> bool:
        """Sleep, waking early on pause, resume or cancel. True if cancelled."""
        self.woken = False
        with suppress(asyncio.TimeoutError):
            await workflow.wait_condition(lambda: self.cancelled or self.paused or self.woken, timeout=seconds)
        return self.cancelled

    async def _save(self, status: str, reason: str | None = None, wait: float | None = None,
                    code: int | None = None) -> None:
        await self._act(broadcast_save_status, self.id, status, reason, wait, code)

    async def _act(self, activity, *args, start_to_close_timeout=timedelta(minutes=1), **options):
        return await workflow.execute_activity(
            activity, args=args, start_to_close_timeout=start_to_close_timeout, retry_policy=RETRY, **options
        )

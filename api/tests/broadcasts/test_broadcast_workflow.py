"""The broadcast workflow's decisions, against Temporal's time-skipping test server with stub
activities: no database, no Meta. Hours of timers run in milliseconds.

    .venv/bin/python -m tests.broadcasts.test_broadcast_workflow

The first run downloads Temporal's test server. Each scenario's history is saved under
workflow_histories/ (commit new ones) and every saved history must replay on the current code.
"""

import asyncio
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from temporalio import activity
from temporalio.client import WorkflowFailureError, WorkflowHandle, WorkflowHistory
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from app.temporal.activities.broadcast import Allowance, Chunk, HeldBack
from app.temporal.workflows.broadcast_workflow import TEMPLATE_PAUSE_REASON, BroadcastWorkflow

failures: list[str] = []
HISTORIES = Path(__file__).parent / "workflow_histories"


def check(label: str, ok: bool) -> None:
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


class Stub:
    """Scripted activity results, and a log of what the workflow did."""

    def __init__(self, *, due=(0,), allowance=("ok",), chunks=("done",), held=(None,), broken=False, chunk_seconds=0.05,
                 still_template_paused=True):
        self.due, self.allowance, self.chunks, self.held = list(due), list(allowance), list(chunks), list(held)
        # Whether the row is still the workflow's 132015 pause when the 12 hour limit runs out.
        self.still_template_paused = still_template_paused
        self.broken, self.chunk_seconds = broken, chunk_seconds
        self.log: list[str] = []
        self.statuses: list[str] = []
        self.reasons: list[str | None] = []
        self.codes: list[int | None] = []

    def activities(self):
        @activity.defn(name="broadcast_due_in")
        async def due_in(broadcast_id: str) -> float:
            return self.due.pop(0) if len(self.due) > 1 else self.due[0]

        @activity.defn(name="broadcast_prepare")
        async def prepare(broadcast_id: str) -> str | None:
            self.log.append("prepare")
            return None

        @activity.defn(name="broadcast_check_allowance")
        async def check_allowance(broadcast_id: str) -> Allowance:
            decision = self.allowance.pop(0) if len(self.allowance) > 1 else self.allowance[0]
            return Allowance(decision)

        @activity.defn(name="broadcast_send_chunk")
        async def send_chunk(broadcast_id: str, budget: int | None) -> Chunk:
            if self.broken:
                raise ApplicationError("ClickHouse is down")
            self.log.append("chunk")
            await asyncio.sleep(self.chunk_seconds)
            outcome = self.chunks.pop(0) if len(self.chunks) > 1 else self.chunks[0]
            if outcome == "account":
                return Chunk(outcome, reason="Fix the template, then press Resume.", code=132015)
            return Chunk(outcome)

        @activity.defn(name="broadcast_save_status")
        async def save_status(broadcast_id: str, status: str, reason: str | None = None,
                              wait: float | None = None, code: int | None = None) -> None:
            self.statuses.append(status)
            self.reasons.append(reason)
            self.codes.append(code)

        @activity.defn(name="broadcast_held_back")
        async def held_back(broadcast_id: str) -> HeldBack | None:
            self.log.append("held_back")
            return self.held.pop(0) if len(self.held) > 1 else self.held[0]

        @activity.defn(name="broadcast_fail_template_paused")
        async def fail_template_paused(broadcast_id: str, reason: str) -> bool:
            self.log.append("fail_template_paused")
            if self.still_template_paused:
                self.statuses.append("FAILED")
                self.reasons.append(reason)
            return self.still_template_paused

        @activity.defn(name="broadcast_complete")
        async def complete(broadcast_id: str) -> None:
            self.log.append("complete")

        return [due_in, prepare, check_allowance, send_chunk, save_status, held_back, fail_template_paused, complete]


async def start(env: WorkflowEnvironment, queue: str) -> WorkflowHandle:
    return await env.client.start_workflow(BroadcastWorkflow.run, str(uuid4()), id=f"broadcast-{uuid4()}", task_queue=queue)


async def run(env: WorkflowEnvironment, stub: Stub, name: str, steer=None) -> WorkflowHistory:
    queue = f"test-{uuid4()}"
    async with Worker(env.client, task_queue=queue, workflows=[BroadcastWorkflow], activities=stub.activities()):
        handle = await start(env, queue)
        if steer:
            await steer(env, handle)
        await asyncio.wait_for(handle.result(), timeout=30)
        history = await handle.fetch_history()
        saved = HISTORIES / f"{name}.json"
        if not saved.exists():
            HISTORIES.mkdir(exist_ok=True)
            saved.write_text(history.to_json())
        return history


async def replay_saved_histories() -> None:
    """A broadcast scheduled or paused across a deploy replays its history on the new code. Guard a
    change to the order of steps with workflow.patched; never re-record a history to make it pass."""
    replayer = Replayer(workflows=[BroadcastWorkflow])
    for path in sorted(HISTORIES.glob("*.json")):
        result = await replayer.replay_workflow(
            WorkflowHistory.from_json(path.stem, path.read_text()), raise_on_replay_failure=False)
        check(f"replay: {path.stem} history runs on this code", result.replay_failure is None)


def models_registered_for_the_worker() -> bool:
    """A fresh process that imports only the broadcast steps, as the worker does, must know every
    table a broadcast row points at, or loading one fails."""
    import subprocess
    code = ("import app.temporal.activities.broadcast; from sqlmodel import SQLModel; "
            "t = SQLModel.metadata.tables['broadcasts']; "
            "assert all(fk.column.table.name in SQLModel.metadata.tables for fk in t.foreign_keys)")
    return subprocess.run([sys.executable, "-c", code], capture_output=True).returncode == 0


async def main() -> int:
    check("worker process registers every table a broadcast references", models_registered_for_the_worker())
    async with await WorkflowEnvironment.start_time_skipping() as env:
        # 1. Scheduled: nothing runs before its time, then it sends until done and completes.
        stub = Stub(due=(7200, 0), chunks=("more", "more", "done"))
        before = await env.get_current_time()
        await run(env, stub, "scheduled")
        waited = await env.get_current_time() - before
        check("scheduled: waited for its start time", waited >= timedelta(hours=2))
        check("scheduled: sent every chunk, then completed",
              stub.log == ["prepare", "chunk", "chunk", "chunk", "held_back", "complete"])
        check("scheduled: shown SENDING while sending", stub.statuses == ["SENDING"])

        # 2. Throttled: WAITING, a 2 minute backoff, then validated and sending again.
        stub = Stub(chunks=("throttled", "done"))
        await run(env, stub, "throttled")
        check("throttled: WAITING, then SENDING again", stub.statuses == ["SENDING", "WAITING", "SENDING"])
        check("throttled: re-validated after the backoff", stub.log.count("prepare") == 2)

        # 3. Pause mid-send, then resume: no chunks while paused, then it finishes.
        stub = Stub(chunks=("more",))

        async def pause_then_resume(env, handle):
            await asyncio.sleep(0.3)
            await handle.signal(BroadcastWorkflow.pause)
            await asyncio.sleep(0.5)
            paused_at = stub.log.count("chunk")
            await asyncio.sleep(0.5)
            check("pause: no chunk runs while paused", stub.log.count("chunk") == paused_at)
            # The API wrote PAUSED; writing it again could land after a quick Resume and undo it.
            check("pause: the workflow leaves an operator's PAUSED to the API", "PAUSED" not in stub.statuses)
            stub.chunks = ["done"]
            await handle.signal(BroadcastWorkflow.resume)

        await run(env, stub, "pause_then_resume", pause_then_resume)
        check("resume: finished after resuming", stub.log[-1] == "complete" and stub.statuses[-1] == "SENDING")

        # 3b. Pause and Resume inside one chunk: the Resume endpoint left the row QUEUED, so the
        # workflow must go back through validation and write SENDING again, not keep looping.
        stub = Stub(chunks=("more", "more", "done"), chunk_seconds=1.0)

        async def pause_and_resume(env, handle):
            await asyncio.sleep(0.3)
            await handle.signal(BroadcastWorkflow.pause)
            await handle.signal(BroadcastWorkflow.resume)

        await run(env, stub, "pause_and_resume", pause_and_resume)
        check("pause+resume in one chunk: validated again and SENDING written again",
              stub.statuses == ["SENDING", "SENDING"] and stub.log.count("prepare") == 2 and stub.log[-1] == "complete")

        # 3c. The chunk read PAUSED, but Resume landed before its result: the newer Resume wins.
        stub = Stub(chunks=("paused", "done"), chunk_seconds=1.0)

        async def resume_before_result(env, handle):
            await asyncio.sleep(0.3)
            await handle.signal(BroadcastWorkflow.pause)
            await handle.signal(BroadcastWorkflow.resume)

        try:
            await run(env, stub, "resume_before_paused_result", resume_before_result)
            resumed = stub.log[-1] == "complete"
        except (asyncio.TimeoutError, WorkflowFailureError):  # stuck paused: time skips to its timeout
            resumed = False
        check("resume before a stale paused result: still resumes", resumed)

        # 3d. Number busy: the wait doubles up to BUSY_MAX, so a long hold isn't polled every second.
        stub = Stub(chunks=("busy",) * 7 + ("done",))
        history = await run(env, stub, "busy_backoff")
        waits = [e.timer_started_event_attributes.start_to_fire_timeout.seconds
                 for e in history.events if e.HasField("timer_started_event_attributes")]
        check("busy: backs off 1, 2, 4, 8, 16, 30, 30 seconds", waits == [1, 2, 4, 8, 16, 30, 30] and stub.log[-1] == "complete")

        # 4. Cancel while scheduled: ends at once, nothing sent.
        stub = Stub(due=(86400,))

        async def cancel(env, handle):
            await asyncio.sleep(0.3)
            await handle.signal(BroadcastWorkflow.cancel)

        await run(env, stub, "cancel_scheduled", cancel)
        check("cancel while scheduled: CANCELLED, nothing sent", stub.statuses == ["CANCELLED"] and not stub.log)

        # 5. An outage that outlasts the retries: FAILED, for Resume.
        stub = Stub(broken=True)
        await run(env, stub, "outage")
        check("outage: FAILED after the retries run out", stub.statuses == ["SENDING", "FAILED"])

        # 6. Daily limit: "wait" rechecks after an hour; "over" pauses.
        stub = Stub(allowance=("wait", "ok"))
        await run(env, stub, "allowance_wait")
        check("allowance wait: WAITING, rechecked, then sent", stub.statuses == ["WAITING", "SENDING"]
              and stub.log == ["prepare", "prepare", "chunk", "held_back", "complete"])
        stub = Stub(allowance=("over",))

        async def over(env, handle):
            await asyncio.sleep(0.5)
            check("allowance over: PAUSED, nothing sent", stub.statuses == ["PAUSED"] and "chunk" not in stub.log)
            await handle.signal(BroadcastWorkflow.cancel)

        await run(env, stub, "allowance_over", over)

        # 7. Meta refuses the account: the workflow pauses on its own, so it writes PAUSED.
        stub = Stub(chunks=("account",))

        async def account(env, handle):
            await asyncio.sleep(0.5)
            check("account refused: PAUSED written, no more chunks",
                  stub.statuses == ["SENDING", "PAUSED"] and stub.log.count("chunk") == 1)
            check("account refused: the pause shows the chunk's reason",
                  stub.reasons[-1] == "Fix the template, then press Resume.")
            check("account refused: the pause records Meta's error code", stub.codes[-1] == 132015)
            await handle.signal(BroadcastWorkflow.cancel)

        await run(env, stub, "account", account)

        # 7b. Meta paused the template (132015) and never reinstated it: FAILED after 12 hours.
        stub = Stub(chunks=("account",))
        before = await env.get_current_time()
        await run(env, stub, "template_pause_timeout")
        waited = await env.get_current_time() - before
        check("template pause, no reinstatement: FAILED after 12 hours",
              stub.statuses == ["SENDING", "PAUSED", "FAILED"] and waited >= timedelta(hours=12)
              and stub.reasons[-1] == TEMPLATE_PAUSE_REASON and stub.log.count("chunk") == 1)

        # 7c. Resumed (Resume or the reinstatement webhook) within the 12 hours: it finishes.
        stub = Stub(chunks=("account", "done"))

        async def resume_in_time(env, handle):
            await asyncio.sleep(0.5)
            await handle.signal(BroadcastWorkflow.resume)

        await run(env, stub, "template_pause_resumed", resume_in_time)
        check("template pause, resumed in time: finishes, never FAILED",
              stub.statuses == ["SENDING", "PAUSED", "SENDING"] and stub.log[-1] == "complete")

        # 7d. After that resume, a pause by hand has no time limit.
        stub = Stub(chunks=("account", "more"))

        async def hand_pause_after_resume(env, handle):
            await asyncio.sleep(0.5)
            await handle.signal(BroadcastWorkflow.resume)
            await asyncio.sleep(0.3)
            await handle.signal(BroadcastWorkflow.pause)
            await asyncio.sleep(0.3)
            await env.sleep(timedelta(hours=13))
            check("pause by hand: still PAUSED after 12 hours", stub.statuses == ["SENDING", "PAUSED", "SENDING"])
            await handle.signal(BroadcastWorkflow.cancel)

        await run(env, stub, "hand_pause_no_limit", hand_pause_after_resume)
        check("pause by hand: cancel still ends it", stub.statuses[-1] == "CANCELLED")

        # 7e. Paused by hand while the chunk that hits 132015 is in flight: still the operator's pause.
        stub = Stub(chunks=("account",), chunk_seconds=1.0)

        async def hand_pause_during_chunk(env, handle):
            await asyncio.sleep(0.3)
            await handle.signal(BroadcastWorkflow.pause)
            await asyncio.sleep(1.5)
            await env.sleep(timedelta(hours=13))
            check("pause by hand during a 132015 chunk: no time limit", "FAILED" not in stub.statuses)
            await handle.signal(BroadcastWorkflow.cancel)

        await run(env, stub, "hand_pause_during_template_pause", hand_pause_during_chunk)

        # 7f. The row moved on just as the 12 hours ran out (an operator's pause whose signal was
        # lost, or a Resume still on its way): not FAILED, no second limit, and the Resume still works.
        stub = Stub(chunks=("account",), still_template_paused=False)

        async def row_moved_on(env, handle):
            await asyncio.sleep(0.5)
            await env.sleep(timedelta(hours=13))
            await env.sleep(timedelta(hours=13))
            check("row moved on at 12 hours: not FAILED, limit tried once",
                  "FAILED" not in stub.statuses and stub.log.count("fail_template_paused") == 1)
            stub.chunks = ["done"]
            await handle.signal(BroadcastWorkflow.resume)

        await run(env, stub, "template_pause_row_moved_on", row_moved_on)
        check("row moved on at 12 hours: the Resume finishes it", stub.log[-1] == "complete")

        # 8. Meta held some back (131049): WAITING a day, then they're queued and sent, then done.
        stub = Stub(held=(HeldBack(86400, "Held back"), HeldBack(0), None))
        before = await env.get_current_time()
        await run(env, stub, "held_back")
        waited = await env.get_current_time() - before
        check("held back: waited the 24 hours before sending again", waited >= timedelta(hours=24))
        check("held back: WAITING, then sent once more, then completed",
              stub.statuses == ["SENDING", "WAITING", "SENDING", "SENDING"]
              and stub.log.count("chunk") == 3 and stub.log[-2:] == ["held_back", "complete"])

        # 8b. Cancelled while waiting to retry: CANCELLED, nothing sent again.
        stub = Stub(held=(HeldBack(86400, "Held back"),))

        async def cancel_held(env, handle):
            await asyncio.sleep(0.5)
            await handle.signal(BroadcastWorkflow.cancel)

        await run(env, stub, "held_back_cancelled", cancel_held)
        check("held back, then cancelled: CANCELLED, no second send",
              stub.statuses[-1] == "CANCELLED" and stub.log.count("chunk") == 1 and "complete" not in stub.log)

        # 8c. Just sent: waits a few minutes for 131049 webhooks, still SENDING, then completes.
        stub = Stub(held=(HeldBack(300), None))
        before = await env.get_current_time()
        await run(env, stub, "held_back_settle")
        waited = await env.get_current_time() - before
        check("held back settle: waited for late webhooks without showing WAITING",
              waited >= timedelta(minutes=5) and "WAITING" not in stub.statuses and stub.log[-1] == "complete")

    await replay_saved_histories()
    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

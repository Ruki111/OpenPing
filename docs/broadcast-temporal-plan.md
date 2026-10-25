# Plan: Broadcasts as Temporal workflows (proper version)

## 1. Approach

Each broadcast is one Temporal workflow, `broadcast-{id}`, that **owns the broadcast's whole life**: wait for the scheduled time, validate, check Meta's daily limit, send chunk by chunk, back off, pause or resume or cancel, complete, then start the reminder. Every wait is a Temporal timer. Every decision is workflow code. Pause, resume and cancel are **signals**. Crash detection and retries come from activity **heartbeats** and **retry policies**.

Postgres stops being the control plane. It keeps two jobs:

1. **Status for the UI.** The workflow is the only writer.
2. **Per-contact duplicate protection.** `taken_through`, `in_flight` and `retry` stay, because Temporal runs activities at least once. A retried chunk must never message someone twice. This is how Temporal expects activities to be written, not a leftover hack.

The sending logic (pacing, opt-outs, payloads, ClickHouse recording, UNKNOWN handling, reminder skips) moves into activities mostly unchanged. RabbitMQ stays for webhooks, imports and inbox replies.

This follows the same pattern as Siddhant's flow automation (`FlowWorkflow`): the workflow decides what happens, and activities do the side effects.

## 2. What gets deleted

| Removed | Replaced by |
| :--- | :--- |
| `consumer.publish_due`, `_republish_soon`, `REPUBLISH_AFTER`, the 1-second scheduler loop | Temporal timers |
| `queue.publish_broadcast`, the broadcast branch of `consumer._on_message`, RabbitMQ `consumer_timeout undefined` | `start_broadcast` (Temporal start) |
| `claimable`, `sender_free`, the advisory-lock claim, `run_broadcast`/`_run_broadcast` | One workflow per broadcast ID. Temporal guarantees one run at a time. |
| `lease_generation`, `LEASE`, `HEARTBEAT`, `_heartbeat`, the lease fence in `_send_one`/`_cas`/`_finish` | Activity heartbeat plus `heartbeat_timeout` |
| `sender_hold`, using `run_after` for backoff and hold decisions | Workflow state, plus a new `WAITING` status for the UI |
| `published_at`, `broadcast_scheduler_batch` | Nothing; no longer needed |
| `CLICKHOUSE_BACKOFF` / Redis-down requeue states | The activity raises, and the Temporal retry policy backs off |
| `_finish` as a state machine (QUEUED + run_after + hold) | The workflow writes status with one `save_status` activity |
| `backfill_sender_numbers`, legacy `upload_id IS NULL` / `phone_number_id IS NULL` paths | Nothing. Pre-launch, there are no legacy rows to support. |

## 3. What stays (moved, not rewritten)

- `_send_one`: per-message send, error classification, opt-out check before dispatch. Only the lease fence is removed.
- `_send_and_record`, `_record`, `_recover`, `_skip_rest`, `_skip_answered`, `_load`, `reminder_skip`.
- The `_TAKE_NEXT` / `_TAKE_RETRY` / `_RECORDED` compare-and-set SQL, without the `lease_generation` clause.
- `_hand_back` logic for a chunk cut off by shutdown: record known rows, put unstarted contacts back on `retry`, mark started-but-unanswered as UNKNOWN. It no longer writes status.
- `_queue_reminder`, `pacing.py`, `allowance.py`, `payload.py`.
- `sender_turn` (per-number Postgres lock), so inbox replies and broadcast chunks on one number never send at the same time.

## 4. Design

### Statuses (written only by the workflow)

| Status | Meaning | `run_after` shows |
| :--- | :--- | :--- |
| `QUEUED` | Waiting for its scheduled time | Scheduled time |
| `SENDING` | Sending chunks | — |
| `WAITING` (new) | Backing off: Meta throttle (2m) or daily limit (1h) | When it retries |
| `PAUSED` | Operator paused it, or Meta refused for an account or template reason | — |
| `COMPLETED` / `FAILED` / `CANCELLED` | Finished | — |

### Workflow

```python
@workflow.defn
class BroadcastWorkflow:
    def __init__(self):
        self.paused = self.cancelled = False

    @workflow.signal
    def pause(self): self.paused = True

    @workflow.signal
    def resume(self): self.paused = False

    @workflow.signal
    def cancel(self): self.cancelled = True

    @workflow.run
    async def run(self, broadcast_id: int) -> None:
        # 1. Scheduled start. Re-read after each timer: a reminder's run_after can be pushed back.
        while (due := await act(due_in, broadcast_id)) > 0:
            if await self._wait(due):            # woke on cancel
                return await act(save_status, broadcast_id, "CANCELLED")

        while not self.cancelled:
            if self.paused:
                await act(save_status, broadcast_id, "PAUSED")
                await workflow.wait_condition(lambda: not self.paused or self.cancelled)
                continue
            # 2. Validate every (re)start: template still approved, connection, WABA, number, audience kept.
            if problem := await act(prepare, broadcast_id):
                return await act(save_status, broadcast_id, "FAILED", problem)
            # 3. Daily limit: returns (decision, budget). "wait" → WAITING 1h; "over" → PAUSED.
            decision, budget = await act(check_allowance, broadcast_id)
            if decision == "wait":
                await act(save_status, broadcast_id, "WAITING", wait=3600)
                await self._wait(3600); continue
            if decision == "over":
                self.paused = True; continue
            # 4. Send chunk by chunk until done, paused, cancelled, or backoff.
            await act(save_status, broadcast_id, "SENDING")
            while not (self.paused or self.cancelled):
                result = await act(send_chunk, broadcast_id, budget)   # heartbeats
                if budget is not None:
                    budget -= result.counted
                if result.outcome == "done":
                    return await act(complete, broadcast_id)            # COMPLETED + reminder workflow
                if result.outcome == "account":
                    self.paused = True
                elif result.outcome == "throttled":
                    await act(save_status, broadcast_id, "WAITING", wait=120)
                    await self._wait(120); break                      # re-validate after backoff
                elif result.outcome == "busy":
                    await workflow.sleep(1)                           # number held by an inbox reply
                if workflow.info().is_continue_as_new_suggested():
                    workflow.continue_as_new(broadcast_id)
        await act(save_status, broadcast_id, "CANCELLED")

    async def _wait(self, seconds: float) -> bool:
        """Sleep, waking early on pause/cancel. True if cancelled."""
        with suppress(asyncio.TimeoutError):
            await workflow.wait_condition(lambda: self.cancelled or self.paused, timeout=seconds)
        return self.cancelled
```

`act(...)` stands for `workflow.execute_activity(...)` with these options:

| Activity | `start_to_close` | Heartbeat | Retry policy |
| :--- | :--- | :--- | :--- |
| `send_chunk` | 10 min | Every 10s, `heartbeat_timeout=30s` | Backoff up to 1 min, `maximum_attempts=10` |
| All others | 1 min | None | Same |

If retries run out, the workflow catches `ActivityError` and saves `FAILED` ("press Resume"), as today.

### Activities (`api/modules/temporal/activities/broadcast.py`, thin wrappers over `sender.py`)

```python
@dataclass
class ChunkResult:
    outcome: str      # "more" | "done" | "busy" | "throttled" | "account"
    counted: int = 0  # sends Meta may count against the daily limit (ACCEPTED + UNKNOWN)

async def due_in(broadcast_id: int) -> float                      # seconds until run_after, 0 if due
async def prepare(broadcast_id: int) -> str | None                # failure reason, or None
async def check_allowance(broadcast_id: int) -> tuple[str, int | None]   # ("ok"|"wait"|"over", budget)
async def send_chunk(broadcast_id: int, budget: int | None) -> ChunkResult
async def save_status(broadcast_id: int, status: str, reason: str | None = None, wait: float | None = None) -> None
async def complete(broadcast_id: int) -> None                     # COMPLETED + _queue_reminder + start_broadcast(reminder)
```

What `send_chunk` does, in order:

1. Take `sender_turn(number)`. If another holder has it, return `busy`.
2. `drain(number)`: send waiting inbox replies first.
3. If `in_flight` is set, `_recover` it. A crash in an earlier attempt leaves this, and it becomes UNKNOWN, never resent.
4. If the budget is spent, `_skip_rest` and return `done`.
5. Take one chunk with the compare-and-set: `retry` first, else the next `rate × inbox_broadcast_slice_seconds` contacts. If there are none, return `done`.
6. Opt-out and reminder skips, then `_send_and_record`, then `_RECORDED`.
7. Return `account`, `throttled` or `more`. On `throttled`, also call `pacing.forget`.

If ClickHouse or Redis is down, it raises, and Temporal's retry handles the backoff. If the worker cancels it (shutdown), it runs the `_hand_back` chunk logic and then re-raises.

### Callers

```python
# broadcasts/queue.py
async def start_broadcast(broadcast_id: int) -> None:      # create, worker startup sweep, reminders
    await client.start_workflow(BroadcastWorkflow.run, broadcast_id, id=f"broadcast-{broadcast_id}",
                                task_queue=FLOW_TASK_QUEUE, id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING)

async def signal_broadcast(broadcast_id: int, signal: str) -> bool:   # pause / cancel; False if no workflow
async def resume_broadcast(broadcast_id: int) -> None:     # signal-with-start "resume": wakes a paused run,
                                                           # or starts a fresh run for FAILED/COMPLETED
```

How the controller uses them:

- **Create:** `start_broadcast`, for both send-now and scheduled.
- **Pause / cancel:** check the DB status as today (`_PAUSABLE` and `_CANCELLABLE` now include `WAITING`), then signal. If no workflow exists, write `CANCELLED` directly; nothing else is writing that row.
- **Resume:** keep today's checks and the `include_unknown` release into `retry`, then `resume_broadcast`.

### Worker (`flow_worker.py`)

- Registers `BroadcastWorkflow` and the activities.
- Loads the WhatsApp connection and initialises ClickHouse.
- On startup, calls `start_broadcast` for every `QUEUED`/`SENDING`/`WAITING` row. This is a safety net for broadcasts whose start failed because Temporal was down. `PAUSED` rows are excluded on purpose.
- Shuts down gracefully on SIGTERM, which cancels running activities so the `_hand_back` logic runs.

## 5. Data & Interfaces

**Schema:**

```sql
ALTER TABLE broadcasts DROP COLUMN IF EXISTS lease_generation;
ALTER TABLE broadcasts DROP COLUMN IF EXISTS published_at;
ALTER TABLE broadcasts DROP COLUMN IF EXISTS sender_hold;
```

`status` gains the value `WAITING`. No other changes. `run_after` stays, as the scheduled or retry time shown in the UI and the reminder's start time.

**API:** endpoints and responses are unchanged. Pause and cancel return as soon as the workflow is signalled. The row shows the new status within about one chunk (~1s).

**Frontend:**

- `-delivery.tsx`: `sender_hold ? "WAITING" : "SCHEDULED"` becomes `status === "WAITING"`. Drop `sender_hold` from the type.
- `index.tsx`: add `WAITING` to `IN_FLIGHT` and the "sending" filter.
- `$id.tsx` (line 150): the scheduled banner uses `status === "QUEUED"` instead of `!sender_hold`. The pause and cancel buttons accept `WAITING`.

**Compose:** `flow-worker` gets the same `DATABASE_URL`/`CLICKHOUSE_URL`/`REDIS_URL`/`INBOX_MEDIA_DIR` env, the `inbox_media` volume (inbox `drain` uploads reply media) and the `depends_on` that `api` has. Remove RabbitMQ's `consumer_timeout undefined`.

## 6. Risks & Edge Cases

- **Worker killed mid-chunk:** heartbeats stop, and after 30s Temporal retries `send_chunk` on another worker. It `_recover`s the chunk (unrecorded contacts become UNKNOWN), then continues. Nobody is messaged twice. Recovery takes about 30s, faster than today's 60s lease.
- **Worker hung but alive while a retry runs:** the `in_flight` compare-and-set means the retry can't take the hung attempt's contacts. It only marks them UNKNOWN. No double send.
- **Deploy or restart:** SIGTERM cancels `send_chunk`, the `_hand_back` logic records and requeues the chunk, and Temporal reruns it on the next worker. Only sends that were cut off mid-request become UNKNOWN, as today.
- **Pause lands mid-chunk:** sending stops after the current chunk, about 1s. Today's `_set_status` already promises this.
- **ClickHouse or Redis down longer than the retries last** (about 10 min): the broadcast becomes `FAILED` with nothing lost, and Resume continues it. Today it waits indefinitely. Accepted as simpler and visible.
- **Temporal down at create:** the row stays `QUEUED`, and the worker's startup sweep starts it. There's no periodic sweep; add one if this ever actually happens.
- **Two broadcasts on one number:** they now send chunk by chunk in turn instead of strictly one after the other (`sender_free` is gone). Each still respects the number's pace, because the limiter is per number inside the worker process.
  - *Ceiling:* this only holds with **one worker process**. With several, chunks for one number could pace in two processes at once. Upgrade path: a task queue per number, or a shared limiter.
- **Daily limit:** checked at every start, resume and backoff, not on every slice as today. *Ceiling:* broadcasts on other numbers sharing the same WABA (business account) can overshoot between checks. Upgrade path: recheck every N chunks.
- **History size:** about one activity per second of sending. The workflow calls `continue_as_new` when Temporal suggests it. Its only input is `broadcast_id`, so a new run re-validates and re-checks the limit, which is harmless.
- **Changing workflow code while runs are in flight:** not a concern before launch. After launch, use `workflow.patched()` for changes.
- **The dev DB changes on startup:** columns are dropped. Stop api before switching branches.
- **To verify in T1 against temporalio 1.34:**
  - Worker shutdown cancels async activities with `CancelledError`.
  - A heartbeat failure cancels the activity.
  - `id_conflict_policy` and `start_signal` are available.

## 7. Verification Plan

**`tests/broadcasts/test_broadcast_workflow.py`** (new; time-skipping environment, stub activities). It checks:

1. Scheduled 2h out: nothing runs before the skipped 2h, then it sends until `done` and `complete` is called.
2. `throttled`: `WAITING` is saved, there's a 120s wait, then validation and sending again.
3. A pause signal mid-send, then resume: `PAUSED` is saved, no chunks run while paused, then it finishes.
4. A cancel signal during the scheduled wait: it ends immediately with `CANCELLED` and no chunk runs.
5. `send_chunk` keeps raising: after 10 attempts the status is `FAILED`.
6. Allowance `over`: the broadcast becomes `PAUSED`. Allowance `wait`: `WAITING` for 1h, then re-checked.

**`tests/broadcasts/test_broadcast_consumer.py`** (rewritten as an end-to-end test with `start_local()`, an in-process Worker, real Postgres, Redis and ClickHouse, and stubbed Meta). It checks:

- Two numbers send in parallel.
- Two broadcasts on one number never send at the same moment.
- A SIGKILL'd worker recovers without resending anyone.
- SIGTERM hands the chunk back and the next worker finishes it.
- `start_broadcast` called three times sends once.

**Other suites** (`test_broadcasts_api.py`, `test_broadcast_pacing.py`, `test_inbox.py`, `benchmarks/benchmark_inbox.py`) switch from calling `run_broadcast` to a shared helper that runs a broadcast to the end through the in-process worker.

**Manual check:**

1. `docker compose up`.
2. Send now, scheduled, pause→resume, cancel while scheduled, and a reminder (temporarily shorten `REMINDER_DELAY`).
3. Watch each `broadcast-<id>` timeline at http://localhost:8233.
4. Send an inbox media reply during a broadcast and confirm it arrives.

## 8. Build Tasks (one commit each, on a branch)

- [ ] **T1: Add `BroadcastWorkflow` and its time-skipping test, using stub activities.** Files: `temporal/workflows/broadcast_workflow.py`, `tests/broadcasts/test_broadcast_workflow.py`. **Done when:** the 6 workflow checks pass and the three SDK behaviours in §6 are confirmed.
- [ ] **T2: Carve `sender.py` into the step functions and add the activity wrappers. Delete the runner, claim, lease, heartbeat and legacy code, and the consumer's broadcast branch.** Files: `broadcasts/sender.py`, `temporal/activities/broadcast.py`, `broadcasts/consumer.py`. **Done when:** a small script calling `prepare → check_allowance → send_chunk…` against `openping_tests` sends a 50-contact broadcast exactly once. (Broadcasts don't run through the app between T2 and T3. That's acceptable on the branch.)
- [ ] **T3: Wire it up.** `start_broadcast`/`signal_broadcast`/`resume_broadcast`, the controller create/pause/cancel/resume, worker registration, the startup sweep and SIGTERM handling, and the compose env and volume. Files: `broadcasts/queue.py`, `broadcasts/controller.py`, `workers/flow_worker.py`, `docker-compose.yml`. **Done when:** send-now, scheduled, pause→resume and cancel all work from the UI, and each shows its timeline in the Temporal UI.
- [ ] **T4: Schema, statuses and frontend.** Drop the 3 columns, add `WAITING` to the controller's allowed sets, update the 3 frontend files, remove `broadcast_scheduler_batch`. Files: `db/session.py`, `broadcasts/model.py`, `broadcasts/controller.py`, `settings.py`, `frontend/.../broadcasts/*`. **Done when:** a throttled broadcast shows "WAITING" in the UI and `grep -rn "sender_hold\|lease_generation\|published_at" api frontend/src` returns nothing.
- [ ] **T5: Move the test suites to the new path.** Files: `test_broadcast_consumer.py`, a shared run-to-end helper, `test_broadcasts_api.py`, `test_broadcast_pacing.py`, `test_inbox.py`, `benchmark_inbox.py`. **Done when:** all of them run green.
- [ ] **T6: Update `docs/broadcast.md`** to describe the workflow lifecycle and statuses. **Done when:** it no longer mentions a scheduler, leases or the RabbitMQ send queue for broadcasts.

## 9. Skipped for now

| Skipped | Add it when |
| :--- | :--- |
| A long-running "sender" workflow per phone number (strict one-after-another, cross-process pacing) | You run more than one worker process, or need strict campaign order on a number |
| Workflow updates (synchronous pause and cancel replies) | The ~1s delay before the status changes bothers anyone |
| A periodic sweep for broadcasts whose start failed | A Temporal outage at create time actually happens |
| A separate task queue and worker for broadcasts | Broadcasts starve flows |
| Moving inbox replies or webhooks off RabbitMQ | There is a reason to |
| Taking `access_token` out of `FlowWorkflowInput` (it shows in Temporal history) | Done: the send activity reads the token when it runs (`tests.flows.test_flow_workflow`) |

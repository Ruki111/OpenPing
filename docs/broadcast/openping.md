# OpenPing broadcasts (how this repo fits the Meta model)

OpenPing already implements the standard “campaign = your DB + per-recipient template sends” pattern under `api/modules/broadcasts/`.

## What we have right now

**Yes — you can run a real Meta WhatsApp broadcast** once sending is configured (`META_ACCESS_TOKEN`, `META_WABA_ID`, `META_PHONE_NUMBER_ID`), you have at least one **APPROVED** template, and contacts with usable phone numbers.

| Area | What exists today |
|------|-------------------|
| **UI** | `/dashboard/broadcasts` — list, new broadcast (test send, schedule, marketing consent), detail view with Pause / Cancel / Resume / Export CSV |
| **API** | Create (now or `scheduled_at`), test send, preview, pause, cancel, resume, CSV export, list sendable templates |
| **Template sends** | Approved STANDARD templates, including LOCATION headers. Carousel / LTO / catalog / AUTH are listed but blocked with a reason |
| **Audience** | Selected contacts; phones normalized; duplicates sent once; opted-out numbers left out |
| **Variables** | Map template placeholders to literals or per-contact fields (e.g. `contact.name`) |
| **Worker** | RabbitMQ consumers in the API process (`consumer.py`), one queue per sending number; requests never send. A 60-second lease reclaims broadcasts whose process died |
| **Fan-out** | One Graph API call per recipient (`sender.py`), bounded concurrency, chunks of 50 |
| **Statuses** | Broadcast: `QUEUED` (now / scheduled / rate-limit backoff, via `run_after`) → `SENDING` → `COMPLETED` / `FAILED`, plus operator `PAUSED` / `CANCELLED`. Recipient: `PENDING` → `IN_FLIGHT` → `SENT` → delivered/read via webhooks, or `FAILED` / `SKIPPED` |
| **Webhooks** | Delivery updates keyed by Meta `wamid`; inbound STOP / START replies maintain the opt-out list |
| **Rate limits** | Transient errors leave recipients `PENDING`; the broadcast backs off 2 min and retries by itself |
| **Opt-out** | `opt_outs` per WABA + number, from STOP replies or the contacts list toggle; re-checked at send time |
| **Errors** | Common Meta codes mapped to readable reasons in the detail view and CSV |
| **Marketing path** | `MARKETING` templates can use MM Lite (`/marketing_messages`) when enabled |
| **Code** | `api/modules/broadcasts/` + frontend under `frontend/src/routes/dashboard/broadcasts/` |

## What we don’t have yet

| Missing | Notes |
|---------|--------|
| Quiet hours | Scheduling exists; no per-timezone send windows |
| Segments / advanced filters | Audience is contact pick, not saved segments |
| Stored opt-in records | Opt-in is an attestation checkbox, not an audit trail |
| Retry frequency-capped (`131049`) | Shown with a reason; no one-click retry after 24h yet |
| Per-country / MPS throttling | Fixed concurrency only (`broadcast_concurrency`) |
| Cost estimates / rich analytics | Basic delivery counts, not funnels or pricing estimates |
| Named **campaign** parent | Today we only have broadcast/send rows — not multi-run campaign history |

We ship **broadcasts** (one send). For **campaign** polish and tracking needs, see [campaign-vs-broadcast.md](./campaign-vs-broadcast.md).

## Mapping

| Meta reality | OpenPing |
|--------------|----------|
| No broadcast API | `Broadcast` + `BroadcastRecipient` tables |
| Template-only outside 24h window | UI + API require an approved, sendable template |
| One Graph call per phone | `sender.run_broadcast` loops recipients |
| Accept ≠ delivered | Status `SENT` on accept; webhooks advance delivery |
| Rate limits | Semaphore (`broadcast_concurrency`, default 10); transient codes stay `PENDING` for resume |
| Marketing path | `category == MARKETING` can use MM Lite (`/marketing_messages`) when enabled |

## Lifecycle in code

1. **Create** (`POST /broadcasts`) — snapshot template name/language/category, variables, recipient rows as `PENDING` (opted-out numbers left out); broadcast `QUEUED` with `run_after` = now or the schedule.  
2. **Worker** (`consumer.py`) — every 15s the scheduler publishes a due `QUEUED` broadcast, or a `SENDING` one whose heartbeat is older than the lease, to its number's RabbitMQ queue; that number's consumer runs it.  
3. **Fan-out** (`sender.py`) — claim broadcast → `SENDING`; re-check the template is still approved; claim recipient chunks (`PENDING` → `IN_FLIGHT` with `SKIP LOCKED`); skip opted-out numbers; call `whatsapp.send_template_message`; heartbeat and stop if paused/cancelled.  
4. **Per-recipient result** — Meta acceptance → `SENT` + `message_id` (wamid); permanent rejection → `FAILED`; explicit throttle → `PENDING` for retry; timeout or server error → `IN_FLIGHT` (unknown, never retried automatically).
5. **Webhooks** — match `wamid` to update delivered / read / failed; STOP / START replies update `opt_outs`.  
6. **Resume** — only picks up `PENDING`; `IN_FLIGHT` (unknown outcome) only with explicit `include_unknown`.

Comments in `model.py` / `sender.py` spell this out: Meta has no bulk object; the broadcast row exists so a fan-out has one thing to name, watch, and report on.

See [how-it-works.md](./how-it-works.md), [open-source-patterns.md](./open-source-patterns.md), and [campaign-vs-broadcast.md](./campaign-vs-broadcast.md). The checklists in this file and in campaign-vs-broadcast are the source of truth for what OpenPing ships today vs what `broadcast-2` might add next.

# Broadcast finish & refine — master plan (v3)

> **Status:** Phases 0–4 implemented on `broadcast-2`. One open item: the §9.4 verification needs a real account (see Phase 1).
> **Branch:** `broadcast-2`, fast-forwarded to `origin/main` before the work started.
> **Goal:** Make **broadcast** production-trustworthy for the common case (STANDARD marketing/utility blasts).
> **Not a goal:** “Support every Meta template type” or ship a Campaign CRM.

v3 was rewritten after checking v2 against the code on `main` and against how hosted products (WATI, AiSensy) and Meta's current docs handle broadcasts. §9 critiques v3 itself.

---

## Critique of v2 (why this rewrite)

| Problem in v2 | Evidence | Fix in v3 |
|---------------|----------|-----------|
| Phase 0 planned a painful merge / “recreate from main” | `git merge-base --is-ancestor HEAD origin/main` → true. `main` already contains broadcasts (PR #3) ported to TanStack (`frontend/src/routes/dashboard/broadcasts/`). | Phase 0 = `git merge --ff-only origin/main`. Minutes, not days. |
| **Stuck `SENDING` after a crash was not covered** | `run_broadcast` claims only when `status != 'SENDING'` (`sender.py`), and Resume returns 409 on `SENDING` (`controller.py`). A dead process leaves the broadcast unrecoverable. | **Lease:** a `SENDING` broadcast whose `updated_at` is older than 5 min is reclaimable. Heartbeat = `updated_at` bumped per chunk. |
| New `UNKNOWN` recipient status + sweeper | `IN_FLIGHT` already means “claimed, outcome not recorded”. Resume already has `include_unknown` (`controller.py:309`). | No new status, no sweeper. `IN_FLIGHT` on a broadcast that isn't `SENDING` is **shown** as “Unknown” in the UI and CSV. |
| `DRAFT` state + Launch endpoint | Means draft editing, PATCH endpoints and a second create path. Test send and schedule cover the safety need. | **No DRAFT.** Create = launch (now or scheduled). Test send happens from the form *before* create. A scheduled broadcast can be cancelled. |
| `SCHEDULED` status + rate-limit `PAUSED` | Both mean “run later”. Rate-limit `PAUSED` still needed a human to press Resume. | One column `run_after`. Scheduled = `QUEUED` with future `run_after`. Rate limit = back to `QUEUED`, `run_after = now + backoff`. The worker resumes it itself. `PAUSED` is for operators only. |
| Separate worker process + compose service | Fan-out is IO-bound async. The durability we need is “something picks it up after restart”, which a poll loop in the API lifespan gives. | **In-process poll loop** started in `api/main.py` lifespan. No new service. Same function can run standalone later. |
| Consent as `contacts.marketing_opt_in` | Contacts are per owner; opt-out is per **phone number on the WABA**. Inbound STOP is never captured: the webhook handles only `statuses`, not `messages` (`webhooks/controller.py`). | **Suppression list** `opt_outs(waba_id, phone)` fed by inbound STOP / “Stop promotions” replies, which is how WATI and AiSensy do it. Opt-in = operator attestation checkbox for MARKETING. |
| Consent rule left open (“pick one UX”) | §6.4 of v2 | **Locked:** opted-out phones are skipped from all broadcasts and shown as `SKIPPED`. |
| Status column migrations feared | `status` columns are plain `VARCHAR`. New columns use the existing additive `_COLUMN_ADDITIONS` in `db/session.py`. | No enum migration. Two `ADD COLUMN IF NOT EXISTS` lines and one new table. |
| `131049` treated as a send-time error | Meta reports per-user marketing caps **via the status webhook** (`failed` + `131049`), after we already counted `SENT`. Already handled in `_handle_status`. | UI copy: “Sent” can later flip to “Failed — frequency cap”. Retrying after 24h → backlog. |

---

## 0. Research notes that shape the design

- **Throughput:** Meta's default is 80 msg/s per phone number, auto-upgradable to 1,000. Exceeding it returns `130429`. Concurrency 10 at ~200–500 ms per call is roughly 20–50 msg/s, so the current default is safely under the limit. Since all broadcasts on one number share that budget, running **one broadcast at a time per process** costs nothing in throughput. ([Meta throughput](https://developers.facebook.com/documentation/business-messaging/whatsapp/throughput))
- **Pair limit `131056`:** too many messages to one user. Already transient. Dedupe already prevents this within one broadcast.
- **Messaging limits:** these are now **per business portfolio** (since Oct 2025), and Meta has been reshaping the tiers in 2025–26. Third-party sources disagree on the numbers. Meta also added “portfolio pacing”, which may hold back part of a large campaign. → **Don't compute tiers locally.** Only show a soft warning on large audiences. Send progress ≠ delivery. ([Meta upcoming limit changes](https://developers.facebook.com/documentation/business-messaging/whatsapp/upcoming-messaging-limits-changes/), [Webex changelog](https://help.webexconnect.io/changelog/whatsapp-supports-business-portfolio-pacing-relaxing-messaging-limit-tiers-and-text-truncation-on-marketing-messages))
- **`131049`:** this cap is per recipient, applies across *all* businesses, comes back via webhook, and Meta advises waiting ≥24h before retrying. ([Meta per-user limits](https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/marketing-templates/per-user-limits/))
- **Industry opt-out:** a STOP quick-reply button plus a keyword rule flips a per-contact “allow broadcast” flag, and START resubscribes. ([WATI](https://support.wati.io/en/articles/11463449-how-to-allow-users-to-opt-out-or-unsubscribe-from-broadcasts), [AiSensy](https://help.aisensy.com/en/articles/9025941-how-to-opt-in-opt-out-users-from-your-whatsapp-broadcasts-in-aisensy))
- **Industry retries:** AiSensy offers “retry failed up to 3× within 24h” as a toggle. ([AiSensy](https://faq.aisensy.com/how-to-retry-failed-messages-up-to-3-times-with-failed-retries)) → backlog. Our transient auto-backoff already covers the safe part.

---

## 1. Locked decisions (override in writing only)

1. **Scope = broadcast, not campaign.** No `Campaign` table.
2. **Template support = STANDARD + LOCATION header.** Carousel, LTO, catalog and AUTH stay blocked through the existing `unsupported_reason` (`payload.py:114`).
3. **Worker = in-process asyncio poll loop** in the API lifespan, Postgres only. Claims are atomic, so multiple API replicas are safe.
4. **No `DRAFT`, no `SCHEDULED` status.** One `run_after` column drives both scheduling and rate-limit backoff.
5. **Opt-out = suppression list per WABA phone**, applied to all broadcasts at create time *and* again at send time.
6. **Opt-in = attestation checkbox** on MARKETING broadcasts (UI only, not stored).
7. **MVP = Phases 0–4.** Backlog items are not “broadcast unfinished”.

---

## 2. Current inventory (verified on `main`)

| Piece | Where | Keep / change |
|-------|-------|---------------|
| `Broadcast` / `BroadcastRecipient` | `api/modules/broadcasts/model.py` | Keep; add `run_after` |
| Chunk claim `PENDING→IN_FLIGHT` + `SKIP LOCKED` | `sender.py` | **Keep** — two concurrent runs can't double-send a recipient |
| Broadcast claim `status != 'SENDING'` | `sender.py` | **Change** to QUEUED-due or stale-lease |
| Transient vs permanent errors | `sender.py` `_TRANSIENT_*` | Keep; add labels |
| Rate limit → broadcast `FAILED` | `sender.py` end of `run_broadcast` | **Change** → `QUEUED` + `run_after` |
| Resume with `include_unknown` | `controller.py:309` | Keep; refuse on `CANCELLED` |
| `BackgroundTasks` kick-off | `controller.py:233,376` | **Remove**; worker picks up |
| Webhook delivery statuses (monotonic, `131049` captured) | `webhooks/controller.py` `_handle_status` | Keep; add inbound STOP handling |
| Schema changes | `db/session.py` `_COLUMN_ADDITIONS` | Reuse |
| Integration test script | `api/test_broadcasts_api.py` (real Postgres, faked Graph) | Extend |
| UI | `frontend/src/routes/dashboard/broadcasts/` (on `main`) | Extend |

---

## 3. Target design

### Status model

**Broadcast** (`VARCHAR`, no migration)

| Status | Meaning | UI label |
|--------|---------|----------|
| `QUEUED` | Worker will run it when `run_after <= now()` | “Scheduled for …” if future, “Waiting — rate limited, retrying at …” if `error` is set, else “Queued” |
| `SENDING` | Held by a worker; `updated_at` is the heartbeat | “Sending” |
| `PAUSED` | Operator paused; `PENDING` remain; Resume → `QUEUED` | “Paused” |
| `CANCELLED` | Terminal; `PENDING` never sent | “Cancelled” |
| `COMPLETED` | No `PENDING` left | “Send finished” (delivery shown separately) |
| `FAILED` | Bug, template gone or no longer APPROVED, Meta not configured | “Failed” + reason |

**Recipient:** `PENDING`, `IN_FLIGHT`, `SENT`, `DELIVERED`, `READ`, `FAILED`, and **`SKIPPED`** (new — opted out). `IN_FLIGHT` on a non-`SENDING` broadcast is shown as “Unknown — may have been sent”.

### Worker loop (`modules/broadcasts/worker.py`, started in lifespan)

```
every 5s:
  id = SELECT id FROM broadcasts
       WHERE (status='QUEUED'  AND run_after <= now())
          OR (status='SENDING' AND updated_at < now() - interval '5 min')
       ORDER BY run_after LIMIT 1
  if id: await run_broadcast(id)    # atomic conditional claim inside; losing the race is fine
```

`run_broadcast` changes:

1. Claim: `UPDATE … SET status='SENDING' WHERE id=? AND (<same predicate>)`.
2. Pre-flight at run time: template exists and is `APPROVED`, Meta is configured. Otherwise `FAILED` + reason.
3. Chunk size 200 → **50**, so Pause/Cancel takes effect within ~50 sends.
4. After each chunk: bump `updated_at` (heartbeat), re-read status, and stop if it is no longer `SENDING`.
5. Before each chunk's send: mark chunk recipients whose phone is in `opt_outs` as `SKIPPED`.
6. Rate limit → `status='QUEUED', run_after=now()+2min, error='Rate-limited by Meta; retrying at …'`.
7. Final status write is **conditional** `WHERE status='SENDING'`, so it never overwrites an operator's `PAUSED`/`CANCELLED`.

### API

```
POST /broadcasts                 + scheduled_at?  → QUEUED, run_after = scheduled_at or now
POST /broadcasts/test            {template_id, variables, contact_id} → one real send, no rows
POST /broadcasts/{id}/pause      QUEUED|SENDING → PAUSED
POST /broadcasts/{id}/cancel     QUEUED|SENDING|PAUSED → CANCELLED
POST /broadcasts/{id}/retry      (exists) PAUSED|FAILED|COMPLETED → QUEUED, run_after=now; 409 on CANCELLED
GET  /broadcasts/{id}/export.csv phone,name,status,label,wamid,error_code,error,updated_at
```

Test send targets one of your **contacts** so `contact.*` variables resolve exactly as in the real run. There is no special-casing.

### Opt-out

- Table `opt_outs(id, waba_id, phone, source, created_at)`, unique `(waba_id, phone)`.
- Webhook `field == "messages"`: also read `value["messages"]`. For text or button replies, normalize the body. `STOP`, `UNSUBSCRIBE` and `STOP PROMOTIONS` → upsert. `START` → delete.
- Create: excluded phones are not inserted, and the response says “N skipped: opted out”.
- Send time: re-checked per chunk (covers opt-outs that arrive after scheduling).
- Contacts UI: “Opted out” badge plus a manual remove/add.

### Idempotency rules (unchanged, still non-negotiable)

1. Claim before the HTTP call. 2. Persist `wamid` before treating as success. 3. Never re-send `SENT/DELIVERED/READ`. 4. `IN_FLIGHT` is only re-sent through explicit `include_unknown`. 5. `131049` is never auto-retried. 6. Row-level `SKIP LOCKED` claims make even two simultaneous runs of one broadcast safe; the lease only governs the *broadcast* status.

---

## 4. Phased delivery

Each phase is shippable and ends green on `api/test_broadcasts_api.py`.

### Phase 0 — Sync (≈10 min)

- [ ] `git merge --ff-only origin/main` on `broadcast-2`.
- [ ] Smoke: create a broadcast in the TanStack UI. With Meta creds available, also confirm one STANDARD send + webhook.
- [ ] Fix stale frontend paths in `openping.md` (`src/app/…` → `src/routes/…`).

### Phase 1 — Durable worker, lease, backoff, pause/cancel (backend)

- [ ] `run_after TIMESTAMPTZ NOT NULL DEFAULT NOW()` via `_COLUMN_ADDITIONS` + index `(status, run_after)`.
- [ ] `worker.py` poll loop; start/stop in `main.py` lifespan; remove `BackgroundTasks` from create/retry.
- [ ] `run_broadcast`: new claim predicate, heartbeat, status re-check, chunk 50, conditional final write, run-time pre-flight.
- [ ] Rate limit → `QUEUED` + `run_after`.
- [ ] `pause` / `cancel` endpoints; `retry` refuses `CANCELLED`.
- [ ] **Verify** which error code (if any) the portfolio messaging limit returns synchronously. Add it to `_TRANSIENT_CODES` if it is “not now” (see §9.4).
- [ ] Tests: rate limit → QUEUED with future `run_after`; stale `SENDING` reclaimed and finishes without re-sending `SENT`; pause mid-run stops after the current chunk; final write doesn't clobber `PAUSED`; cancel then retry → 409.

### Phase 2 — Schedule, test send, UI controls

- [ ] `scheduled_at` on create (must be in the future; native `<input type="datetime-local">`, sent as ISO with offset).
- [ ] `POST /broadcasts/test` + “Send test” button in the new-broadcast form.
- [ ] Detail page: Pause / Cancel / Resume buttons, plus status labels from §3 (scheduled, rate-limited waiting, unknown).
- [ ] Large-audience soft warning on the form (no tier math).
- [ ] Tests: scheduled broadcast not sent before `run_after`, sent after; test send makes exactly one Graph call and no rows.

### Phase 3 — Opt-out & consent

- [ ] `opt_outs` table; inbound STOP/START in the webhook.
- [ ] Exclude at create; `SKIPPED` at send time.
- [ ] MARKETING attestation checkbox (blocks submit until ticked).
- [ ] Contacts list badge + manual opt-out toggle.
- [ ] Tests: STOP webhook → phone skipped in the next broadcast; STOP arriving after scheduling → `SKIPPED` at send; START re-enables.

### Phase 4 — Errors, export, LOCATION, docs

- [ ] `error_label(code)` dict (`131049`, `131026`, `131047`, `131056`, `130429`, `132000`, `132001`, missing code) → included in the detail API and CSV.
- [ ] `GET /broadcasts/{id}/export.csv` (stdlib `csv`, streamed).
- [ ] LOCATION header: form fields (lat, long, name, address) + `build_components` branch; drop LOCATION from `unsupported_reason`.
- [ ] Detail UI: copy that separates send progress from delivery; failure breakdown by label; note that “Sent” can later flip to a frequency-cap failure.
- [ ] Refresh `openping.md` / `README.md` have/don't-have.
- [ ] **MVP acceptance (§5) signed off.**

### Backlog (not blocking “broadcast done”)

1. **Retry frequency-capped** (`131049`) recipients, enabled ≥24h after send. Cheap and high value, so it goes first after MVP.
2. Exponential backoff + auto-`PAUSED` after N hours with no progress.
3. Standalone worker entrypoint (`python -m modules.broadcasts.worker`) + `BROADCAST_WORKER` toggle, once the API scales horizontally or sends must be isolated.
4. Opt-in audit trail (`consent_source`, `consented_at` on contacts).
5. Quiet hours, saved segments, carousel/LTO/catalog, messaging-tier display, metrics/alerts, Campaign parent.

---

## 5. MVP acceptance criteria

1. Create (now or scheduled) → worker fan-out → webhooks update delivery. No `BackgroundTasks` left in the send path.
2. Killing the API mid-send: after restart the broadcast resumes within ~5 min, with no recipient sent twice. Rows that were mid-call show “Unknown”.
3. A rate limit leaves the broadcast `QUEUED` with a visible retry time, and it continues without a click.
4. Pause / Cancel take effect within one chunk; Cancel is final.
5. Opted-out phones (via STOP reply or manual toggle) are never messaged by any later broadcast.
6. Test send works from the form. Non-supported template types can't be created and the UI says why.
7. CSV export + human-readable failure labels.
8. Tests in §4 pass.

---

## 6. Non-goals

Campaign table / journeys / A/B · consumer WhatsApp broadcast lists · guaranteed handset delivery · Redis/Celery · template-type zoo · local messaging-tier math.

---

## 7. Verify checklist (before coding)

- [ ] Agree with §1 (especially: no DRAFT, in-process worker, opt-out blocks *all* broadcasts).
- [ ] Confirm the STOP keyword list (and any non-English keywords your markets need).
- [ ] Confirm lease 5 min / backoff 2 min / chunk 50 defaults.

---

## 8. Related docs

| File | Role |
|------|------|
| [README.md](./README.md) | Index |
| [how-it-works.md](./how-it-works.md) | Meta model |
| [open-source-patterns.md](./open-source-patterns.md) | Industry patterns |
| [openping.md](./openping.md) | Have / don't have (refresh in Phase 4) |
| [campaign-vs-broadcast.md](./campaign-vs-broadcast.md) | Campaign stays later |

---

## 9. Critique of v3 (known weaknesses, accepted on purpose)

| # | Weakness | Why accepted | Upgrade path |
|---|----------|--------------|--------------|
| 1 | Worker lives in the API process: an API crash-loop also stops sends. | Fan-out is IO-bound async; durability comes from the DB, not the process. Same function can move out. | Backlog #3 |
| 2 | One broadcast at a time per process: a 100k send delays a small urgent one by ~30–60 min. | All broadcasts share one number's 80 msg/s, so parallel runs wouldn't finish sooner overall. | Priority column / round-robin by chunk |
| 3 | Fixed 2-min backoff can retry for hours against a 24h messaging cap. | Each retry is a handful of rejected (unbilled) calls; status stays honest and visible. | Backlog #2 |
| 4 | **Unverified:** the error code Meta returns *synchronously* when the portfolio messaging limit is hit. If it isn't in `_TRANSIENT_CODES`, every remaining recipient goes `FAILED` instead of waiting. | Biggest risk in the plan, so verifying it is a Phase 1 task. | Add the code; or treat unknown 13xxxx throttling codes as transient |
| 5 | Opt-out matching is exact keywords; misses “please stop”, other languages. | Matches WATI/AiSensy behaviour; the button reply is the main path. | Configurable keyword list |
| 6 | Opt-in is an unstored checkbox, so there is no audit trail. | Meta puts consent on the business; storing it is CRM scope. | Backlog #4 |
| 7 | Opt-out blocks utility broadcasts too (e.g. outage notices). | Safer default; utility blasts are rare. | Per-broadcast “ignore opt-outs (utility only)” override |
| 8 | No DRAFT: can't save half-built broadcasts. | Schedule + cancel + test send cover “check before it goes”. | Add DRAFT if users ask |
| 9 | `SENT` can flip to `FAILED 131049` hours later, so early “success” numbers overstate. | Meta behaviour; handled by copy, not code. | — |
| 10 | Messaging-limit facts partly come from vendor docs that disagree. | The plan does no tier math, so the numbers don't affect correctness. | — |

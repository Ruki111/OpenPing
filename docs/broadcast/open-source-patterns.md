# How open-source / product stacks implement WhatsApp broadcast

Patterns below show up repeatedly. Names and repos change; the architecture does not.

## Shared architecture (almost everyone)

```
HTTP API  →  Campaign (DB)  →  Queue / workers  →  Meta Cloud API
                ↑                      ↓
           Contacts / segments    Webhooks → status updates
```

| Concern | Typical approach |
|---------|------------------|
| Campaign object | Your DB: name, template id, status, counters |
| Audience | Snapshot contacts at activate time (don’t re-query a live filter mid-send) |
| Send | One Graph call per phone; never assume bulk |
| Concurrency | Semaphore / worker pool / MPS throttle |
| Retries | Transient HTTP/Meta codes only; permanent failures stay failed |
| Idempotency | Claim rows (`PENDING` → `IN_FLIGHT`) before send so crashes don’t double-bill |
| Delivery | Webhooks keyed by `wamid` |
| Rate limits | Global MPS + sometimes per-country queues |
| Consent | Flag on contact; filter audience before enqueue |

## Notable open-source / related projects

### [PeretzNiro/whatsapp-campaign-sender](https://github.com/PeretzNiro/whatsapp-campaign-sender)

Full-stack campaign sender on Cloud API (Node/Express/TS, React, Postgres, Docker).

- Campaigns + CSV contacts + template sync  
- **Per-country throttling** with separate queues (`p-queue`)  
- Webhooks + delivery analytics  
- Dry-run, retries with backoff  

Good reference for “productized fan-out + country-aware rate limits”.

### [nikunj-taneja/seedhibaat](https://github.com/nikunj-taneja/seedhibaat)

Self-hosted Cloud API automation (Go + SQLite durable work).

- Durable inbox for Meta (and optional Shopify) webhooks  
- Bounded outbound workers  
- Segments, **consent enforcement**, campaign activate that revalidates frozen audience  
- CLI-first ops (no heavy write UI)  

Good reference for “survives restarts” and consent as a first-class gate.

### [ashararsi/laravel-whatsapp-cloud](https://github.com/ashararsi/laravel-whatsapp-cloud)

Laravel conversation + campaign platform (Meta and/or Twilio).

- Admin campaigns UI  
- Queue-backed bulk sends (`whatsapp:campaigns:run`)  
- Templates, contacts, analytics, rate-limit health  

Good reference for “CRM + campaigns in one admin”.

### [anupPradhan0/WhatsApp-Campaigner](https://github.com/anupPradhan0/WhatsApp-Campaigner)

Campaign API with **RabbitMQ** async pipeline (create returns fast; worker sends).

- `pending` → `processing` → `delivered` / `failed`  
- DLQ for permanent failures  
- Gateway abstracted (stub → swap Meta / Twilio / Gupshup)  

Good reference for “API + separate worker + dead-letter”.

### Hosted product docs (same Meta rules)

- **Iterable / Klaviyo / Twilio** WhatsApp campaign docs: templates only for initiation, messaging tiers, marketing frequency capping, opt-in. Useful as plain-language mirrors of Meta policy.

## Timing & throttling patterns you’ll see

1. **Fixed delay** — e.g. 50–100 ms between sends (simple; wastes capacity).  
2. **Concurrency cap** — N in flight (OpenPing-style semaphore).  
3. **Token bucket / MPS** — match Cloud API throughput (~tens msg/s).  
4. **Per-country queues** — some countries / quality paths need slower send.  
5. **Schedule + quiet hours** — store `scheduled_at`; worker wakes at window.  
6. **Pause on 429 / 130429** — stop fan-out, leave recipients retryable, resume later.  
7. **Don’t retry `131049` immediately** — wait ~24h+ for that user.

## Status model that works in production

Per **campaign**: `draft` → `scheduled` / `queued` → `sending` → `completed` / `failed` / `cancelled`.

Per **recipient**: `pending` → `in_flight` → `sent` → `delivered` → `read` | `failed`.

Rules of thumb:

- Campaign failure ≠ every recipient failed (partial success is normal).  
- Only webhooks move past `sent`.  
- Resume only requeues `pending` (and carefully recovers stuck `in_flight` after a crash timeout).

## What “good” looks like for OpenPing-class products

- Template-only sends outside the 24h window  
- Audience snapshot + dedupe  
- Claim-before-send to avoid double-charge on restart  
- Distinguish transient vs permanent Meta errors  
- Webhook-driven delivery metrics  
- Explicit marketing vs utility path (MM Lite when enabled)  
- Consent / opt-out fields before marketing blasts  

See also [openping.md](./openping.md) for how this repo already maps onto that.

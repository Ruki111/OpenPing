# OpenPing API

## WhatsApp message templates

A template must be approved by Meta before it can be sent. OpenPing submits
each new template to the WhatsApp Cloud API, stores it as `PENDING`, and then
tracks the review outcome through two independent paths.

### Status lifecycle

```
POST /templates/  ──►  Meta review  ──►  APPROVED
                                    └──►  REJECTED (rejected_reason set)
```

`status` starts at `PENDING` and moves to `APPROVED`, `REJECTED`, `PAUSED`,
`DISABLED`, `IN_APPEAL`, `PENDING_DELETION` or `DELETED`. `DRAFT` is the one
state Meta does not know about: it means the Cloud API credentials were
missing, so the template was saved locally but never submitted.

### Path 1 — webhooks (push, primary)

Meta calls `POST /webhooks/whatsapp` when a template changes. Three fields
are handled:

| Field | Updates |
|---|---|
| `message_template_status_update` | `status`, `rejected_reason` |
| `message_template_quality_update` | `quality_score` |
| `template_category_update` | `category` |

The endpoint is public — it authenticates with the `X-Hub-Signature-256`
HMAC rather than the session cookie, so `META_APP_SECRET` must be set for
anything other than local development. It always answers `200`: a non-2xx
makes Meta retry and eventually disable the subscription.

Delivery needs all three of these, and silently delivers nothing if any is
missing:

1. **Callback URL verified.** In the Meta App Dashboard, under WhatsApp →
   Configuration, set the callback URL to `https://<host>/webhooks/whatsapp`
   and the verify token to your `META_WEBHOOK_VERIFY_TOKEN`. Meta sends a
   `GET` handshake, which `verify_subscription` answers.
2. **Webhook fields subscribed.** Tick `message_template_status_update` (and
   the quality/category fields if you want them) on the same page.
3. **WABA subscribed to the app.** `POST /{waba-id}/subscribed_apps`. Check
   with `GET /{waba-id}/subscribed_apps`.

For local testing, point the callback URL at an ngrok tunnel.

### Path 2 — sync (pull, reconciliation + import)

`POST /templates/sync` walks the WABA's template list and, for each one:

- **already known here** — folds status, rejection reason, quality score,
  category and components onto the row
- **not known here** — imports it, with `owner_id` NULL

Import is the only way templates created in WhatsApp Manager ever reach us,
and component reconciliation is the only way an edit made there is noticed.
It is also the answer to "is it approved yet?" without waiting, and the
repair path for webhook events missed while the service was down.

Both paths converge on `apply_meta_state`, so the result is the same
whichever observes a change first, and replaying an event is a no-op.

A row whose `meta_template_id` has vanished upstream is marked `DELETED` —
but only when the pagination walk completed cleanly and returned a non-empty
list. A truncated walk must never be read as "everything was deleted".

### Scoping

Templates are scoped by **WABA**, not per user. A template is an asset of the
WhatsApp Business Account: its name is unique within that account and anyone
sending on it can use it, so a per-user view would hide templates that are
demonstrably shared and produce duplicate-name errors nobody could diagnose.

`owner_id` is kept as creator metadata — useful for showing who submitted
something — and is NULL for imported templates. It is never used for access
control. `_active_waba_id()` in `modules/templates/controller.py` is the seam:
it returns the global `META_WABA_ID` today and becomes a per-tenant lookup if
credentials ever move into the database.

### Validation

`modules/templates/schemas.py` rejects the placeholder layouts Meta bounces,
turning an opaque Graph API error into a `422` the builder can point at:

- a variable at the start or end of the header or body — Meta counts
  trailing punctuation as the end, so `...on {{3}}.` still counts as trailing
- variables not numbered sequentially from `{{1}}`
- two variables side by side
- an example count that does not match the variable count
- variables in a footer, or more than one in a header

URL buttons are the exception: their single `{{1}}` must sit at the end.

### Configuration

```
META_GRAPH_VERSION=v21.0
META_ACCESS_TOKEN=          # System User token — see below
META_WABA_ID=
META_PHONE_NUMBER_ID=
META_APP_SECRET=            # signs webhook payloads
META_WEBHOOK_VERIFY_TOKEN=  # any string; echoed during the handshake
```

Use a **System User** token from Business Manager. Tokens from the Graph API
Explorer are short-lived (~1 hour); a `fb_exchange_token` grant extends that
to ~60 days, but only a System User token does not expire.

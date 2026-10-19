# OpenPing webhook listener: request flow, validation, parsing, and errors

Reviewed: **19 October 2026**, against repository revision **`aabcef9`** and its current working tree.

This is a code-based explanation of OpenPing's existing WhatsApp listener. It describes what the implementation actually does, including responses and failure paths. Proposed improvements are identified separately.

Related reading:

- [Meta webhook protocol and integration guide](whatsapp-webhooks.md)
- [Webhook event types and OpenPing coverage](whatsapp-webhook-event-types.md)
- [Messaging study checklist](README.md)

## Contents

1. [Current architecture](#1-current-architecture)
2. [Entry points and public routing](#2-entry-points-and-public-routing)
3. [Credential loading](#3-credential-loading)
4. [GET verification](#4-get-verification)
5. [POST signature validation](#5-post-signature-validation)
6. [JSON parsing and event dispatch](#6-json-parsing-and-event-dispatch)
7. [Delivery receipt processing](#7-delivery-receipt-processing)
8. [Incoming messages and opt-outs](#8-incoming-messages-and-opt-outs)
9. [Template processing](#9-template-processing)
10. [Transactions and acknowledgments](#10-transactions-and-acknowledgments)
11. [Error and response matrix](#11-error-and-response-matrix)
12. [Malformed payload handling](#12-malformed-payload-handling)
13. [Development relay](#13-development-relay)
14. [Logging and observability](#14-logging-and-observability)
15. [Isolation and authorization boundaries](#15-isolation-and-authorization-boundaries)
16. [Checks performed for this study](#16-checks-performed-for-this-study)
17. [Recommended follow-up work](#17-recommended-follow-up-work)
18. [Source map and limits](#18-source-map-and-limits)

## 1. Current architecture

The listener is a pair of **FastAPI HTTP endpoints inside the API process**:

```text
GET  /webhooks/whatsapp   → verify a callback subscription
POST /webhooks/whatsapp   → receive and process an event callback
```

The POST endpoint verifies the request, parses JSON, performs database operations and any template refetches, commits, and normally returns HTTP 200. There is no separate durable webhook inbox or webhook-processing queue in this path.

The existing broadcast worker sends outgoing messages. It does not receive or drain webhook requests. Those requests are handled concurrently by the API server.

```mermaid
flowchart TD
    M[Meta HTTPS request] --> P[Public ingress or development tunnel]
    P --> A[FastAPI authentication middleware]
    A --> G{HTTP method}
    G -->|GET| V[Verify mode and verify token]
    V --> C[Return plain challenge or error]
    G -->|POST| S[Read raw body and verify HMAC]
    S --> J[Parse JSON and inspect envelope]
    J --> D[Dispatch incoming and template changes]
    D --> R[Process grouped delivery statuses]
    R --> T[Commit database transaction]
    T --> O[Return received and applied JSON]
    S --> E[Signature or configuration error]
    D --> F[Unhandled exception can return 500]
    R --> F
    T --> I[Commit IntegrityError: rollback and return 503]
```

This diagram represents normal routing and selected error branches. Parsing can also return early with HTTP 200, and exceptions outside the final commit handler can escape.

## 2. Entry points and public routing

### 2.1 Router registration

[`api/main.py`](../../api/main.py) includes the router from [`webhooks/route.py`](../../api/modules/webhooks/route.py). The router has prefix `/webhooks`, and its GET/POST paths are `/whatsapp`.

The GET route translates dotted query names into Python arguments:

| HTTP query parameter | Function argument |
| --- | --- |
| `hub.mode` | `mode` |
| `hub.verify_token` | `token` |
| `hub.challenge` | `challenge` |

All three are optional at the FastAPI parameter-definition level. The controller applies the actual checks.

The POST route receives a Starlette/FastAPI `Request` and an `AsyncSession` dependency. There is no Pydantic webhook body schema on this route, so FastAPI does not validate the event structure before the controller runs.

### 2.2 Authentication middleware

[`AuthenticationMiddleware`](../../api/modules/middlewares/auth.py) has an exact public-path exception for `/webhooks/whatsapp`. Consequently, Meta does not need an OpenPing session cookie, user account, or browser login.

Authentication for GET is the verification-token check. Authentication for POST is the HMAC check, subject to the development bypass described below. Normal user-role permission checks are not part of webhook dispatch.

The exception is path-based, not method-based. Sending an unsupported method does not make the endpoint a general-purpose API; FastAPI still applies its route/method matching.

**Trailing slash:** `/webhooks/whatsapp/` is a different middleware path. Without a session cookie it currently receives 401 from the authentication middleware before a router slash redirect can help. Use the exact configured callback path.

### 2.3 Public URL and proxy prefixes

[`_webhook_url`](../../api/modules/whatsapp/route.py#L16) uses `PUBLIC_API_URL` when set, otherwise the request base URL, then appends `/webhooks/whatsapp`.

That function displays a URL; it does not configure DNS, TLS, a tunnel, or proxy rules. A direct public API origin can use `/webhooks/whatsapp`. A frontend origin forwarding `/api` may need `/api/webhooks/whatsapp` externally, provided the proxy removes `/api` before forwarding.

The development frontend's [`vite.config.ts`](../../frontend/vite.config.ts) implements that `/api` rewrite. The standalone development relay uses the direct `/webhooks/whatsapp` path instead.

CORS configuration is for browser access. It does not authenticate Meta or replace POST signature validation.

## 3. Credential loading

Relevant settings in [`settings.py`](../../api/modules/environment_variable_settings/settings.py):

| Setting | Listener use |
| --- | --- |
| `APP_ENV` | Controls the missing-app-secret development bypass |
| `META_WEBHOOK_VERIFY_TOKEN` | GET handshake comparison |
| `META_APP_SECRET` | POST HMAC signing key |
| `META_WABA_ID` | Active account context and helper fallback |
| `META_PHONE_NUMBER_ID` | Active business sender setting; not a general inbound validation gate |
| `META_ACCESS_TOKEN` | Authenticated template component refetches |
| `META_CREDENTIALS_SOURCE` | Environment versus database connection selection |
| `PUBLIC_API_URL` | Displayed public callback base |

The configured verify token and app secret have different purposes. The access token is used when OpenPing calls Graph API; it is not the HMAC key.

During the lifespan in `main.py`, OpenPing initializes the database and calls [`load_into_settings`](../../api/modules/whatsapp/connection.py#L72). That helper resolves environment or database credentials and mirrors one active connection into process-local `settings.meta_*`.

In `auto` mode, development can use environment credentials when supplied; otherwise the database connection is selected. `GET /whatsapp/connection` can also reload the connection into the serving process.

The webhook handler reads this already-loaded settings object; it does not resolve a different connection from the database for each callback. A change loaded by one replica does not by itself prove all other replicas have refreshed. Multiple apps/accounts and credential rotation need explicit propagation and trusted routing design.

The POST session dependency constructs an async session, but obtaining that session is not itself proof that a database query ran before signature verification. SQLAlchemy sessions acquire database connections as needed.

## 4. GET verification

Source: [`verify_subscription`](../../api/modules/webhooks/controller.py#L113).

The function performs these checks in order:

1. If no verify token is configured, raise HTTP 503 with `detail="WhatsApp is not connected"`.
2. Require `mode == "subscribe"`.
3. Compare the supplied token and configured token using `hmac.compare_digest` on encoded bytes.
4. If mode/token fails, raise HTTP 403 with `detail="Verification failed"`.
5. Require a non-empty challenge, otherwise return HTTP 400.
6. Return a plain-text response containing the challenge.

Success normally looks like:

```http
HTTP/1.1 200 OK
Content-Type: text/plain; charset=utf-8

123456789
```

The challenge is not wrapped in JSON. Encoding the tokens before comparison also avoids the non-ASCII string limitation of `compare_digest`.

**Validated behavior:** a correct mode/token with no challenge now returns HTTP 400. The earlier empty-200 behavior was reproduced and fixed in the [database-backed reliability work](webhook-reliability.md).

GET verification does not prove that webhook fields are enabled, the app is subscribed to the correct WABA, or actual POST signatures can be verified. Those are separate setup steps in the [integration guide](whatsapp-webhooks.md#4-subscriptions-the-three-configuration-layers).

## 5. POST signature validation

Sources: [`receive_event`](../../api/modules/webhooks/controller.py#L334), [`verify_signature`](../../api/modules/webhooks/controller.py#L139).

### 5.1 The exact sequence

The controller first executes:

```python
raw_body = await request.body()
verify_signature(raw_body, request.headers.get("x-hub-signature-256"))
```

Only after successful verification does it call `await request.json()`. Reading JSON from this same request uses its retained body; OpenPing does not reconstruct JSON for the signature calculation.

The digest is:

```text
HMAC-SHA256(
    key     = configured Meta app secret encoded as bytes,
    message = original request body bytes
).hexdigest()
```

Whitespace, Unicode encoding, JSON escaping, and trailing newlines therefore affect verification. Semantically equivalent JSON with changed bytes needs a different signature.

### 5.2 Configuration and signature branches

| Condition | Current behavior |
| --- | --- |
| Secret configured | Continue to header/digest validation |
| Secret missing, `APP_ENV=development` | Log a warning and accept the request without checking the signature |
| Secret missing outside development | HTTP 503, `WhatsApp is not connected` |
| Header missing or not starting exactly with `sha256=` | HTTP 401, `Missing X-Hub-Signature-256` |
| Digest does not match | HTTP 401, `Invalid signature` |
| Digest matches | Continue parsing |

The final comparison uses `hmac.compare_digest` on byte strings. The implementation compares the hexadecimal text after the first `=` to its lowercase `hexdigest()` output. It does not separately parse hex or enforce a 64-character format before comparison; ordinary malformed values fail the comparison.

HTTP header-name lookup is case-insensitive, but this implementation's header-value prefix and textual digest comparison are exact. It does not normalize alternative uppercase digest text.

### 5.3 What the signature does and does not establish

The HMAC authenticates the body against the configured app secret. It does not enforce freshness, identify an OpenPing user, check the active sender phone ID, or provide replay protection by itself.

The missing-secret bypass is selected by `APP_ENV`, not by whether a request comes from localhost. A development instance exposed through a tunnel uses the same bypass when its secret is unset.

The current handler has no explicit request-body cap before `await request.body()`. Limits may exist in an external ingress, but they are not implemented by this function. The development relay has its own separate cap.

## 6. JSON parsing and event dispatch

### 6.1 Early exits

After signature verification:

| Input | Current action |
| --- | --- |
| JSON decoding raises `ValueError` | Log `Webhook body was not JSON`; return 200 with an empty applied list |
| Parsed JSON is not a dictionary | Log `Webhook body was not a JSON object`; return the same 200 response |
| `object` is not `whatsapp_business_account` | Return the same 200 response |
| Valid WABA envelope | Traverse entries/changes and process recognized fields |

The common early response is:

```json
{"received": true, "applied": []}
```

These early exits occur before the final `session.commit()`. They do not store a raw callback for later review. Signature validation still happens first unless the development bypass applies.

### 6.2 Normal dispatch order

The controller creates:

- An `applied` response list.
- A shared component-refetch budget initialized to five.
- `delivery_batches`, a dictionary grouping outgoing statuses by WABA ID.

For every dictionary-shaped entry and change:

1. Read `change.field` and `change.value`.
2. Skip a non-dictionary `value`.
3. For `messages`, collect list-shaped statuses and handle inbound keyword replies immediately.
4. For one of the four supported template fields, call `_handle_change` immediately.
5. Ignore other fields.

After all changes have been visited, process the collected delivery batches sorted by WABA ID. Each batch's status entries are sorted by provider message ID.

This means delivery processing is deferred within the same request until after inbound/template dispatch. It is not deferred to a background job. Sorting provides consistent lock ordering; it does not sort events by provider timestamp or guarantee chronological processing.

### 6.3 Meaning of the response

A normal response can include recipient/template/opt-out changes:

```json
{
  "received": true,
  "applied": [
    {
      "broadcast_id": 123,
      "message_id": "wamid.EXAMPLE",
      "status": "READ",
      "field": "messages"
    }
  ]
}
```

The example IDs are synthetic. `received=true` means the handler acknowledged that request path; it is not a guarantee that every input element was retained or applied.

An empty `applied` list can mean no matching recipient, an early receipt retained for later reconciliation, an ignored field/status, no state change, an early parsing exit. It is not a reliable duplicate counter or success/failure summary.

## 7. Delivery receipt processing

Sources: [`_handle_status`](../../api/modules/webhooks/controller.py#L212), [`record_status`](../../api/modules/broadcasts/delivery.py#L19), [`apply_receipt`](../../api/modules/broadcasts/delivery.py#L57).

### 7.1 Filtering and mapping

`_handle_status` requires a non-empty list of statuses and a non-empty WABA ID. A direct helper call with `waba_id=None` falls back to the configured WABA. The public dispatcher instead supplies a string derived from `entry.id`; a missing ID becomes an empty string and causes status handling to return without applying anything.

It keeps dictionary-shaped entries with a truthy `id`, sorts them by stringified message ID, lowercases `status`, and applies this mapping:

| Provider status | Stored value |
| --- | --- |
| `sent` | `SENT` |
| `failed` | `FAILED` |
| `delivered` | `DELIVERED` |
| `read` | `READ` |

Unknown values, including `played`, are ignored. Provider status timestamps and recipient metadata are not retained by this helper.

For `failed`, the helper uses the **first** error and chooses a message in this order: `error_data.details`, title, message, then a default explanation. It stores the error code and chosen explanation; the complete error array is not retained.

### 7.2 Durable receipt state

[`DeliveryReceipt`](../../api/modules/broadcasts/model.py#L99) stores:

- `message_id`, the primary key.
- `waba_id`.
- Current projected status.
- Error code and explanation.
- Local `updated_at` time.

It is a latest-state record, not an append-only webhook history. There is no raw request, provider event timestamp, phone ID, or full error array on this model.

The upsert only advances an existing receipt when the WABA matches and the incoming status has a stronger local priority:

```text
SENT = 1 < FAILED = 2 < DELIVERED = 3 < READ = 4
```

The follow-up select reads the effective row after the upsert. A receipt already owned by another WABA is not applied for the new WABA. `apply_receipt` then conditionally updates matching broadcast recipients within the receipt's WABA scope and returns the changed recipient information.

### 7.3 Early callbacks and sender reconciliation

The webhook commits unmatched receipts even if no broadcast recipient currently has that `wamid`. When the sender later persists an accepted send, [`_persist_outcomes`](../../api/modules/broadcasts/sender.py#L193) calls the same `record_status` mechanism and adopts any stronger stored receipt.

```text
Webhook READ arrives before sender saves provider ID.
    → delivery_receipts retains READ.
Sender saves its accepted-send outcome.
    → shared receipt reconciliation finds READ.
Recipient finishes with READ rather than losing the early callback.
```

This is an important existing reliability feature. It does not provide general callback replay, all-event deduplication, or an unlimited event audit trail.

## 8. Incoming messages and opt-outs

Sources: [`_handle_inbound`](../../api/modules/webhooks/controller.py#L252), [`_reply_text`](../../api/modules/webhooks/controller.py#L84).

The current listener does not implement a general chat inbox. It reads incoming messages to recognize opt-out/opt-in keywords.

### 8.1 Supported text extraction

| Incoming shape | Extracted content |
| --- | --- |
| `type="text"` | `text.body` |
| `type="button"` | `button.text` |
| `type="interactive"` | `interactive.button_reply.title` |
| Other types/subtypes | Empty text |

It uppercases the content, trims/collapses whitespace, and matches the **whole** normalized string:

| Action | Accepted words |
| --- | --- |
| Opt out | `STOP`, `STOP PROMOTIONS`, `UNSUBSCRIBE`, `OPT OUT` |
| Opt in | `START`, `SUBSCRIBE` |

For example, `"  stop   promotions  "` matches. `"don't stop the sale"` does not.

### 8.2 Database writes

The handler requires a dictionary message with a truthy `from`, converts that value to digits, and uses the supplied entry WABA ID:

- Opt-out: insert `OptOut(waba_id, phone, source="keyword")`, ignoring conflicts on `(waba_id, phone)`.
- Opt-in: delete the matching opt-out row.

The response appends an action record even when the database operation changes no rows. Therefore repeated action records in `applied` do not necessarily mean duplicate database records were created.

The delete does not distinguish a prior keyword opt-out from a manual opt-out. That is the current behavior; a future source-aware consent policy needs a deliberate decision.

### 8.3 Limits

- Incoming message IDs, content, provider timestamps, and conversation history are not stored here.
- The normalizers cover English keywords only.
- List selections, Flow replies, media, reactions, and provider `user_preferences` have no general inbox processing in this handler.
- Message `from` is required and reduced to digits; newer non-phone identity forms need explicit support.
- The helper does not require a valid/non-empty WABA ID or validate the receiving `metadata.phone_number_id` against the configured sender.
- Repeatable insert/delete operations do not solve ordering: an old STOP redelivery after a newer START can change preference state incorrectly.

## 9. Template processing

Sources: [`_handle_change`](../../api/modules/webhooks/controller.py#L281), [`_template_for`](../../api/modules/webhooks/controller.py#L175), [`apply_meta_state`](../../api/modules/templates/controller.py#L143).

### 9.1 Lookup and supported fields

The handler requires `message_template_id`, converts it to a string, and looks up a local template by `Template.meta_template_id`. An unknown template is logged and ignored. Webhooks do not import a missing template; explicit synchronization performs that import.

| Field | Current action |
| --- | --- |
| `message_template_status_update` | Map supported lifecycle events and apply rejection reason |
| `message_template_quality_update` | Apply `new_quality_score` |
| `template_category_update` | Apply `new_category` |
| `message_template_components_update` | Fetch current provider components, map them, merge media handles, apply them |

The template lookup itself has no explicit incoming WABA comparison. This differs from delivery recipient application, which includes WABA scoping.

### 9.2 Lifecycle and state updates

`_status_from_event` uppercases event values. It maps the supported local lifecycle values and aliases `REINSTATED` to `APPROVED`. Events such as `FLAGGED` do not produce a status update. Unknown values are logged.

`apply_meta_state` updates changed properties, normalizes rejection reason `NONE` to no reason, and sets local update timestamps. An unknown status event can still accompany a reason update; “no status transition” does not mean the entire event is necessarily a no-op.

There is no provider-event-time comparison protecting template state from delayed lifecycle events. Provider quality/category values are applied without a dedicated Pydantic callback schema.

Upcoming category notifications need separate handling: in that form, `new_category` is current, while `correct_category` and `category_update_timestamp` describe the future change. The current listener reads only `new_category`.

### 9.3 Component refetch behavior

[`_fetch_components`](../../api/modules/webhooks/controller.py#L183) skips a refetch if Meta configuration is unavailable. Otherwise it calls Graph API through [`get_message_template`](../../api/modules/whatsapp/client.py#L171) with a five-second timeout argument.

- At most five component refetches are attempted per callback, across all entries/changes.
- They are awaited sequentially in the request path.
- A `MetaApiError` is logged and converted to no component update.
- A component-mapping exception is logged and converted to no update.
- Exhausting the budget logs a warning and leaves remaining templates to synchronization.

The HTTP client translates HTTPX network errors into `MetaApiError`. The timeout argument configures HTTPX operation timeouts; it is not a hard five-second deadline for the entire callback. Multiple refetches plus database work can exceed the development relay's 20-second upstream socket timeout.

There is no durable retry task created for skipped/failed component refetches. The code relies on a later synchronization/reconciliation operation. A failure can be acknowledged with 200 even though the local components remain stale.

## 10. Transactions and acknowledgments

The POST route uses [`get_session`](../../api/modules/db/session.py), which yields an async session and closes it when dependency handling ends.

Most recognized changes share that request's transaction. The listener does not commit each change independently. After dispatch and grouped receipt processing, it executes:

```python
try:
    await session.commit()
    if applied:
        logger.info("Applied %d WhatsApp webhook update(s)", len(applied))
except IntegrityError as error:
    await session.rollback()
    logger.exception("Webhook commit failed; requesting redelivery")
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Webhook could not be persisted; retry later",
    ) from error

return {"received": True, "applied": applied}
```

### 10.1 Scope of that exception handler

Only the final commit/logging block is inside this `try`. An `IntegrityError` raised earlier by `session.execute`, a query, or an autoflush can escape and result in 500. Other commit exception types can also escape.

Commit-time integrity failures now trigger rollback and HTTP 503 so Meta can retry. Normal duplicate handling remains in the conditional upserts. The previous acknowledgment-after-rollback behavior was reproduced and fixed; see the [reliability report](webhook-reliability.md).

When an exception escapes before successful commit, normal session cleanup releases the session and its uncommitted transaction. That cleanup should not be confused with the explicit rollback in the narrow handler. Real database rollback/locking behavior was not exercised by the isolated probes in this study.

### 10.2 What is durable before acknowledgment

For the normal processed path, recognized database updates are committed before returning the response. However:

- Ignored/unsupported events are not retained as raw callbacks.
- Parsing early exits do not commit or retain an event.
- The commit-integrity branch rolls back and returns 503 rather than acknowledging lost work.
- Component-fetch failures can be skipped and acknowledged.
- No general event inbox or quarantine record preserves these cases.

Thus HTTP 200 is not a uniform promise that all input event data has been durably stored.

## 11. Error and response matrix

The response depends on where processing exits or fails. The previous “always 200” description has been corrected:

| Condition | HTTP behavior | Database/retention behavior |
| --- | --- | --- |
| GET valid mode/token/challenge | 200, plain challenge | No message update |
| GET correct mode/token, missing challenge | 400 JSON detail | No message update |
| GET invalid mode/token | 403 JSON detail | No message update |
| GET no configured verify token | 503 JSON detail | No message update |
| POST no app secret in production | 503 JSON detail | No event processing |
| POST no app secret in development | Continues without signature verification | Remaining behavior depends on payload |
| POST missing/wrong-prefix signature | 401 JSON detail | No event processing |
| POST mismatched digest | 401 JSON detail | No event processing |
| Signed malformed JSON | 200, empty `applied` | Not retained |
| Signed JSON scalar/list | 200, empty `applied` | Not retained |
| Signed wrong webhook object | 200, empty `applied` | Not retained |
| Unknown field/template/status | Normally 200 | Unknown event content not retained; an unmatched recognized receipt is a different case |
| Early recognized status without matching recipient | Normally 200 | Receipt retained for later sender reconciliation |
| Successful recognized changes | 200 with action records | Committed |
| Component API/mapping failure handled locally | Normally 200 | Failed component change skipped; other work can commit |
| Commit-time `IntegrityError` | 503 JSON detail | Explicit rollback; redelivery can persist later |
| Earlier handler/query `IntegrityError` | Normally 500 | Unhandled in the commit catch |
| Other unhandled parsing/handler/DB exception | Normally 500 | No successful final commit |
| Development relay upstream connection/socket failure | 502 from relay | Backend may have failed, still be running, or already committed |
| Development relay malformed `Content-Length` | 400 from relay | Request not forwarded |
| Development relay length outside accepted bounds | 413 from relay | Request not forwarded |

HTTPException failures are handled by FastAPI as normal HTTP errors. Unhandled exceptions ordinarily become framework/server 500 responses; an external proxy can introduce other responses or connection failures. There is no application-wide custom webhook exception handler registered in `main.py`.

Meta's [WhatsApp endpoint guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint) documents 200 acknowledgment and retries for failed delivery. A returned 200 suppresses provider retry for that delivery, including when our code intentionally ignored its contents. Failed commit persistence now returns 503. A callback response alone does not establish subscription or production readiness.

## 12. Malformed payload handling

The code has useful local type checks, but no complete schema validation.

| Input shape | Current result |
| --- | --- |
| Non-dictionary entry/change element | Skipped |
| Non-dictionary change `value` | Skipped |
| Missing/empty `entry` | No changes; reaches final commit |
| Truthy non-iterable `entry`, such as `1` | Can raise `TypeError` and return 500 |
| Truthy non-iterable `changes` or incoming `messages` | Can raise during iteration |
| Statuses not a list | Not processed as statuses |
| Status elements without ID or not dictionaries | Filtered out |
| Failed status with `errors` as a dictionary | Accessing `errors[0]` can raise and return 500 |
| Text/button/interactive content with incorrect nested types | `.get()` calls can raise |
| Malformed/unhashable `field` value | Set-membership checks can raise |

A structurally invalid but correctly signed callback can therefore cause 500, while malformed JSON is deliberately acknowledged. These are separate behaviors.

The isolated probes reproduced signed `entry=1` and dictionary-shaped `errors` as 500 responses. This shows a validation gap, not that normal Meta payloads always have those malformed shapes.

Recommended handling is to distinguish temporary failures from invalid/unsupported data, retain authenticated invalid data in a bounded quarantine, and validate containers before processing. A broad “catch everything and return 200” would hide failures without solving durability.

## 13. Development relay

Source: [`api/dev_webhook_relay.py`](../../api/dev_webhook_relay.py).

The repository provides an optional local relay intended as a tunnel target:

```text
Public tunnel HTTPS origin
    → 127.0.0.1:18080
        → relay
            → 127.0.0.1:8000/webhooks/whatsapp
```

This is a code-supported development arrangement, not verification that this exact tunnel is currently running.

### 13.1 What it forwards

- GET and POST on exactly `/webhooks/whatsapp`.
- The query string and body bytes read according to `Content-Length`.
- `Content-Type`, `X-Hub-Signature-256`, and `User-Agent` headers.
- The upstream status, content type, and returned body.

Other paths return 404. The relay suppresses its own request logging. Signature verification occurs in the backend; the relay does not calculate or verify HMACs.

### 13.2 Limits and failures

| Setting/behavior | Value |
| --- | --- |
| Bind address | `127.0.0.1:18080` |
| Upstream | `127.0.0.1:8000` |
| Maximum declared body length | `1,048,576` bytes, exactly 1 MiB |
| Upstream socket timeout | 20 seconds |
| Invalid numeric length | 400 |
| Negative or over-limit length | 413 |
| Caught upstream `OSError` | 502 |

The relay relies on `Content-Length`; it does not implement a general chunked-body decoder. A missing length is treated as zero by this implementation.

Meta's [webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview#payload-size) allows payloads up to 3 MB. The relay's smaller limit can reject a legitimate large callback before it reaches the listener. This matters for large batches/history and should be considered in development/load-test coverage.

A relay 502 does not prove that the backend made no change. If an upstream timeout occurs while the backend continues processing, the backend might commit and Meta might retry. Durable idempotency remains necessary.

Keep tunnel request inspection disabled as documented by the relay: the verification query contains a secret and POSTs can contain customer data.

## 14. Logging and observability

[`RedactQuerySecrets`](../../api/modules/middlewares/access_logging.py) is attached to Uvicorn's access logger in `main.py`. It parses and redacts query keys matching `hub.verify_token`, `access_token`, or `token`, including encoded parameter names and case variations.

It is a filter for a particular Uvicorn log-record shape. It does not automatically redact reverse-proxy logs, tunnel inspection, arbitrary application logs, database credentials, or request bodies logged elsewhere.

### 14.1 Current controller logs

| Log condition | What it tells us |
| --- | --- |
| Missing-secret development warning | Request signatures are being bypassed |
| Unknown/non-status lifecycle event | No mapped lifecycle transition |
| Unknown local template | Template was not updated/imported |
| Component API/refetch/mapping failure | Components were skipped |
| Component budget exhausted | Additional component events were left to synchronization |
| Malformed JSON/non-object body | Early acknowledged input |
| Applied update count | Action records returned after commit |
| Commit persistence failure | Commit raised an integrity error, was rolled back, and returns 503 |

The controller does not provide structured per-event processing outcomes, persistent quarantine, processing-lag metrics, or a webhook retry ledger. Unknown subscription fields are generally skipped without a dedicated diagnostic log.

Useful follow-up metrics include signature rejection count, missing-secret count, parsing outcome, callback size, acknowledgment latency, database commit failures, skipped component fetches, unknown fields, and unmatched receipt counts. `len(applied)` alone cannot supply these measurements.

## 15. Isolation and authorization boundaries

### Existing boundaries

- Session-cookie authentication is intentionally bypassed only on the exact public webhook path.
- POST HMAC authentication uses the configured app secret, except for the documented development bypass.
- Delivery receipt advancement checks WABA ownership.
- Recipient updates are constrained to broadcasts in that WABA.
- Sender persistence and callbacks share receipt reconciliation.

### Boundaries that need explicit design before multi-account scaling

- The listener does not generally reject a callback because `metadata.phone_number_id` differs from the active sender.
- Template lookup is based on provider template ID without an incoming WABA check.
- Inbound keyword processing uses the entry's WABA value without a dedicated authorized-asset lookup.
- One active app secret/connection is mirrored into process settings.
- No per-event replay/freshness policy is applied to inbound preferences or template state.

These are code observations and design gaps. They are not proof of an unauthenticated production exploit. Authentication, trusted app context, account authorization, sender routing, and idempotency are separate controls that should be reviewed together.

## 16. Checks performed for this study

### 16.1 Isolated request probes

These 21 probes record the original inspection before the two reliability fixes. The historical table below retains those observations. Current missing-challenge behavior is 400, and commit integrity failures now return 503. The [new reliability suite](webhook-reliability.md) tests the updated behavior against real PostgreSQL.

**21 checks passed** using the installed FastAPI/HTTPX stack, source-extracted listener functions, the actual route declarations, and source-extracted authentication middleware in a fresh in-memory ASGI application.

The probe supplied synthetic settings, mocked sessions/dispatch dependencies, and synthetic bodies. It did not import/start the real application, read production credentials, connect to PostgreSQL, contact Meta, run a tunnel, or send WhatsApp messages.

| Checked behavior | Observed result |
| --- | --- |
| GET correct mode/token/challenge | 200, exact plain challenge without login |
| GET missing challenge | 200, empty body |
| GET wrong token | 403 |
| GET no configured verify token | 503 |
| POST missing signature | 401 |
| POST valid signature over different bytes | 401 |
| POST uppercase signature prefix | 401 |
| POST production missing app secret | 503 |
| POST development missing secret | Unsigned request accepted |
| Signed malformed JSON | 200; no commit called |
| Signed non-object JSON | 200; no commit called |
| Signed other webhook object | 200; no commit called |
| Empty valid WABA envelope | 200 after commit called |
| Mocked commit-time `IntegrityError` | Rollback called, then 200 |
| Mocked other commit failure | 500 |
| Mocked pre-commit handler `IntegrityError` | 500; narrow commit catch not entered |
| Signed non-iterable `entry` | 500 |
| Signed failed-status dictionary `errors` | 500 |
| Trailing-slash webhook path without session | 401 from authentication middleware |
| STOP phrase normalization | Whitespace/case normalization matches expected phrase |
| Lifecycle mapping | `REINSTATED` → `APPROVED`; `FLAGGED` → no mapped status |

These confirm response/control-flow behavior. Mocked commits do not establish database durability, rollback, row locking, SQL correctness, or production proxy behavior. The development relay was inspected statically rather than exercised over a live socket.

### 16.2 Existing repository tests

- [`test_broadcast_edge_cases.py`](../../api/test_broadcast_edge_cases.py): signed delivery callbacks, ordering/concurrency, early receipts, invalid signatures, WABA scoping.
- [`test_broadcasts_api.py`](../../api/test_broadcasts_api.py): broadcast and signed webhook fixtures, including STOP/START.
- [`test_webhook_logging.py`](../../api/test_webhook_logging.py): Uvicorn query-token redaction.
- [`test_whatsapp_connection.py`](../../api/test_whatsapp_connection.py): connection/settings behavior.
- [Earlier broadcast validation](../broadcast/testing-2026-10-18.md): prior recorded integration/live evidence.

The database-backed suites were not rerun for this documentation task. Prior test reports are historical evidence, not new production validation.

## 17. Recommended follow-up work

The following are recommendations, not implemented changes:

| Priority | Work | Why it matters |
| --- | --- | --- |
| First | Require signatures on public test/production receivers and verify configuration propagation | Avoid accidental development bypass or stale replica secrets |
| First | Persist authenticated callbacks in a durable inbox before acknowledging | Preserve ignored/failed events for replay and recovery |
| Done | Return 503 after commit integrity failure and retain duplicate upserts | Verified by rollback/redelivery tests |
| First | Validate nested payload types and retain malformed authenticated inputs | Make response behavior predictable without silent loss |
| First | Enforce documented account/phone routing policy for each event family | Prepare for multiple senders/accounts |
| Next | Process slow refetch/domain work from durable background jobs | Bound acknowledgment latency and support retries |
| Next | Add incoming message history and source-aware preference ordering | Support a real inbox and reliable consent state |
| Next | Retain provider timestamps, full errors, and immutable delivery events | Support audits, latency analysis, and reconciliation |
| Next | Handle template scheduled-category/lifecycle changes explicitly | Keep sendability and operator information accurate |
| Next | Align ingress/relay payload limits and timeout strategy | Avoid rejecting valid batches or inducing retries |
| Next | Add structured outcomes, metrics, quarantine alerts, and crash/replay tests | Make failures visible and recoverable |

The existing PostgreSQL-backed broadcast queue does not automatically solve webhook durability. A PostgreSQL inbox can provide durable acceptance without first introducing another queue product. Broker selection should follow measured workload requirements.

None of the checks here establish that the current listener handles 7 million recipients' callback volume. Load-test ingress, database writes, contention, template work, reporting, and replay separately from audience preparation and send throughput.

## 18. Source map and limits

| Source | Main contribution |
| --- | --- |
| [`api/main.py`](../../api/main.py) | Lifespan, middleware, router registration, log filter |
| [`webhooks/route.py`](../../api/modules/webhooks/route.py) | Actual GET/POST signatures and dependencies |
| [`webhooks/controller.py`](../../api/modules/webhooks/controller.py) | Verification, parsing, dispatch, domain handling, commit catch |
| [`middlewares/auth.py`](../../api/modules/middlewares/auth.py) | Public-path authentication exception |
| [`middlewares/access_logging.py`](../../api/modules/middlewares/access_logging.py) | Query credential redaction |
| [`db/session.py`](../../api/modules/db/session.py) | Async session dependency and lifecycle |
| [`broadcasts/delivery.py`](../../api/modules/broadcasts/delivery.py) | Receipt upserts, priority, WABA-scoped recipient updates |
| [`broadcasts/model.py`](../../api/modules/broadcasts/model.py) | Receipt and opt-out fields/constraints |
| [`broadcasts/sender.py`](../../api/modules/broadcasts/sender.py) | Reconciliation with accepted send outcomes |
| [`templates/controller.py`](../../api/modules/templates/controller.py) | Shared template-state application and synchronization |
| [`whatsapp/client.py`](../../api/modules/whatsapp/client.py) | Provider refetch and HTTP-error translation |
| [`whatsapp/connection.py`](../../api/modules/whatsapp/connection.py) | Credential source and process-local mirror |
| [`whatsapp/route.py`](../../api/modules/whatsapp/route.py) | Public URL generation and connection reload |
| [`dev_webhook_relay.py`](../../api/dev_webhook_relay.py) | Optional local tunnel forwarding and independent limits |
| [`frontend/vite.config.ts`](../../frontend/vite.config.ts) | Development `/api` proxy rewrite |
| [`api/README.md`](../../api/README.md) | Setup instructions and reliability-suite commands |

Provider context is sourced from the [official endpoint guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint) and [official overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview), retrieved during the preceding research. The companion guides contain the broader reference catalog.

This study documents source behavior and isolated control-flow checks. It does not assert that every branch was tested, that all externally deployed infrastructure matches repository examples, or that subscriptions/production secrets were inspected. No application code or live provider configuration was changed.

Document validation checked local file links, section anchors, source-definition line anchors, JSON examples, and the syntax of the Python handler snippets. The recorded probe count and development-relay constants were also checked against their local evidence.

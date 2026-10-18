# Send attempts, failures, and retries

Research date: **19 October 2026**. Group 2 study guide. Attempt storage and retry-policy changes are pending.

## Why attempts need their own history

A logical message is the intention to contact one recipient. An attempt is one request made to fulfill that intention. One message can have several rejected attempts and one successful attempt. Overwriting the recipient's current error cannot explain that history.

An HTTP timeout can occur after the provider has accepted the message. A database rollback also cannot undo an external HTTP send. Therefore distinguish known rejection from unknown outcome before deciding whether another request is safe.

## Current OpenPing behavior

The [sender](../../api/modules/broadcasts/sender.py) stores the latest provider ID and error on the recipient. There is no separate send-attempt table in the [model](../../api/modules/broadcasts/model.py).

- Local payload problems become `FAILED` before any provider call.
- Configured throttle errors or HTTP 429 return the recipient to `PENDING`; the campaign uses a fixed two-minute backoff.
- Selected timeouts/server errors and errors without a provider code become `IN_FLIGHT`, preserving uncertainty.
- A response containing a message ID becomes `SENT`; a response missing that ID remains `IN_FLIGHT`.
- Normal resume sends only `PENDING`. The controller's `include_unknown` option explicitly releases uncertain attempts and carries duplicate risk.

These are code observations, not a claim that every error classification is correct for every Meta endpoint. The client can use `/messages` or the configured marketing endpoint; validate both contracts.

## Proposed attempt record

| Information | Why keep it |
| --- | --- |
| Internal attempt ID, logical message ID, attempt number | Trace each request without confusing it with a retrying job. |
| Account, receiving/sending number identity, endpoint and API version | Explain which provider context handled the attempt. |
| Started/finished timestamps and outcome category | Distinguish processing, rejected, accepted, and unknown. |
| Provider message ID, HTTP status, provider code/subcode | Reconcile callbacks and classify failure. |
| Sanitized response summary and payload fingerprint | Investigate failures without retaining credentials or unnecessary message content. |
| Retry eligibility, next attempt time, reason, operator action | Explain automated and manual retry decisions. |

Persist the attempt intent before sending and the outcome afterward. A crash between those commits must remain visible as an unresolved attempt, not become an automatic resend.

## Research and pending policy

Use Meta's [error-code reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes) to build an endpoint-specific classification table. This page returned HTTP 429; the existing application's code list has not been independently recertified here. Do not publish a blanket rule that every 5xx or every non-2xx response is safely retryable.

Study bounded retries, exponential backoff, jitter, account-wide throttles, per-recipient limits, retry budgets, and an operator review path for ambiguity. Confirm any provider idempotency or status-lookup feature before relying on it; this guide assumes neither exists. See [idempotency](messaging-idempotency.md).

## Future verification plan

Plan failures before request transmission, connection loss after provider acceptance, database failure after response, throttle responses, exhausted retry budgets, and manual release of uncertain attempts. Capture the provider-call count as well as database state when these checks are later implemented.

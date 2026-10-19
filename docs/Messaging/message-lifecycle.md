# Message lifecycle and delivery state

Research date: **19 October 2026**. Group 2 study guide. Scope: documentation only; changes to application behavior remain pending.

## Understand the three lifecycles

A campaign groups recipients. A worker performs work on that campaign. Each recipient's message has a separate delivery outcome. Finishing a worker run means there is no more work it can currently send; it does not prove delivery to every recipient.

Meta's send response supplies a provider message ID (`wamid`). Subsequent status callbacks identify the message whose status changed. Meta's official [template-send example](https://www.postman.com/meta/whatsapp-business-platform/request/lwtlz1k/send-message-template-interactive) and [status object reference](https://www.postman.com/meta/whatsapp-business-platform/folder/fuaee8l/statuses-object) explain these identifiers. The latter also contains legacy On-Premises fields: do not assume every listed field or status applies to Cloud API. Use the [Cloud API status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) when implementing; that developer page was rate-limited during this research.

## Current OpenPing behavior

See [models](../../api/modules/broadcasts/model.py), [sender](../../api/modules/broadcasts/sender.py), and [receipt reconciliation](../../api/modules/broadcasts/delivery.py).

| Recipient state | Meaning in the current application |
| --- | --- |
| `PENDING` | Waiting for a send attempt; corresponds to a conceptual queued message. |
| `IN_FLIGHT` | Claimed before a request; can also mean the outcome became unknown. |
| `SENT` | A send response supplied a provider ID, or a sent callback was recorded. |
| `DELIVERED` | Delivery confirmed through a callback. |
| `READ` | Read status confirmed through a callback. |
| `FAILED` | Local preparation failed, a request was refused, or a failure callback arrived. |
| `SKIPPED` | Suppressed before sending because of an opt-out. |

Broadcast states are separately `QUEUED`, `SENDING`, `COMPLETED`, `FAILED`, `PAUSED`, and `CANCELLED`. Recipients are claimed and committed before HTTP requests. Normal resume only sends `PENDING` recipients.

The current receipt reducer uses `SENT < FAILED < DELIVERED < READ`. That is OpenPing's reconciliation policy, not a universal Meta state ordering. It lets stronger delivery evidence replace a failure and prevents stale callbacks from lowering a delivered/read state. The receipt table stores the latest reduced state, not a full event history.

## Design questions before implementation

- Should active transmission and unknown outcome become distinct states? Today both use `IN_FLIGHT`.
- Should provider acceptance and a provider `sent` callback have separate timestamps or states? Today both map to `SENT`.
- Which transitions are legal for retries, manual reconciliation, pause, and cancellation?
- Which event timestamp is retained, and how are contradictory events explained without losing history?
- When does a campaign stop accepting late reporting updates? Worker completion currently does not stop receipt reconciliation.

Example: a request succeeds, the worker finishes, and a read callback arrives later. The campaign can remain `COMPLETED` while its recipient changes from `SENT` to `READ`. A timeout without a provider ID instead remains unresolved; elapsed time alone is not delivery-failure evidence.

## Future verification plan

Check each allowed transition, a callback arriving before send persistence, delayed read after completion, duplicate failure after read, and cancellation while a chunk is active. These are planned checks, not results from this documentation work. Continue with [retry handling](send-attempts-and-retries.md) and [reporting](campaign-reporting.md).

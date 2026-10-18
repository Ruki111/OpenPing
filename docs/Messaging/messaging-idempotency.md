# Duplicate prevention and webhook idempotency

Research date: **19 October 2026**. Group 2 study guide. This records existing safeguards and proposed extensions.

## Understand the boundaries

Idempotency means repeating an operation does not add another logical effect. Different boundaries need different identities: campaign creation, recipient preparation, queue delivery, outbound HTTP attempts, inbound messages, status callbacks, and analytics ingestion.

A unique queue job ID prevents duplicate queue entries only within its documented lifetime. It does not prove that the provider received one HTTP request. Similarly, processing a repeated callback safely does not prevent duplicate outgoing sends.

## Current OpenPing safeguards and limits

The [sender](../../api/modules/broadcasts/sender.py) conditionally claims a broadcast, then marks a recipient chunk `IN_FLIGHT` and commits before HTTP calls. A restart does not automatically resend those uncertain recipients. This avoids a common crash-related resend but may leave messages requiring reconciliation.

The [receipt reducer](../../api/modules/broadcasts/delivery.py) upserts one `DeliveryReceipt` per provider message ID and accepts only stronger status evidence for the same WABA. Sender persistence and webhook processing serialize through that receipt. The current reducer avoids repeated counter increments by deriving reports from recipient state. See the existing [reliability evidence](webhook-reliability.md) for previously executed checks; none were rerun for this guide.

These safeguards do not establish exactly-once delivery. The current model also lacks a campaign/normalized-phone unique constraint and a complete callback event log.

## Proposed identity map

| Boundary | Candidate stable identity; pending design |
| --- | --- |
| Create campaign | Owner + client request key, with request fingerprint validation. |
| Prepare recipient | Campaign + canonical destination, enforced in the database. |
| Execute attempt | Internal attempt ID linked to the logical message. |
| Inbound message | Account + receiving number + provider message ID. |
| Delivery observation | Provider message ID + status + event timestamp + relevant event attributes. |
| Analytics event | Durable application event ID reused on every transfer retry. |

One provider message ID can legitimately have sent, delivered, read, and failed observations. Deduplicating an event log on message ID alone would discard meaningful history. Maintain both immutable observations and a current-state projection if that design is chosen.

## Failure example

Worker A sends a message. Meta accepts it, but the response is lost. A replacement worker sees no provider ID. Reusing the local attempt ID is useful for auditing, but cannot force Meta to deduplicate a new request unless the specific endpoint documents that capability. Keep the outcome unknown and require the chosen reconciliation policy.

PostgreSQL's [unique constraints](https://www.postgresql.org/docs/16/ddl-constraints.html) and [INSERT conflict handling](https://www.postgresql.org/docs/16/sql-insert.html) are relevant tools for enforcing local identities under concurrency. They cannot atomically include an external provider's side effect.

## Pending decisions and future checks

Define identity scopes, retention of deduplication keys, payload mismatch handling, late-event correction, and manual retry authorization. Later verify concurrent campaign creation, replayed preparation batches, repeated callbacks, and crashes around each commit/send boundary. Continue with [campaign reporting](campaign-reporting.md).

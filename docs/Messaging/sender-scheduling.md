# Sender identity and per-number scheduling

Research date: **19 October 2026**. Group 5 design study. Sender serialization is a priority requirement; its implementation is pending.

## Define the invariant precisely

For one WhatsApp `phone_number_id`, only one campaign may be actively issuing sends at a time across all API instances and workers. Different sender IDs may progress independently, subject to their actual provider/account limits. This is an OpenPing requirement, not a claim that Meta prohibits concurrent requests.

The business phone-number ID is distinct from the WABA ID, a displayed phone string, an owner ID, or a campaign ID. Meta's official [send-template request](https://www.postman.com/meta/whatsapp-business-platform/request/o65u5m5/send-message-template-text) uses the phone-number ID in its request path. Use stable provider identity for scheduling; a WABA can contain more than one sending number.

## Current OpenPing behavior

The [connection](../../api/modules/whatsapp/model.py) stores one deployment-wide WABA and phone-number ID. A [campaign](../../api/modules/broadcasts/model.py) snapshots WABA but not phone-number ID. The [client](../../api/modules/whatsapp/client.py) reads the current sending number from settings. The polling worker at the time (since replaced by [RabbitMQ](queue-decision.md)) processed one campaign per process; the sender claim protects a campaign row, not every campaign sharing a sender.

Consequently, two worker processes can claim different campaigns for the same active number. A process-local semaphore or an atomic update on one campaign cannot enforce the sender-wide invariant. Supporting multiple independent numbers also requires changing the connection/routing model; it is not already achieved by adding a queue key.

## Candidate scheduling flow

1. Persist the intended sender identity and its account association with the campaign.
2. Prepare the audience under the chosen readiness policy.
3. Place the campaign into a deterministic per-number waiting order.
4. Acquire durable sender ownership and then activate the eligible campaign using a recoverable protocol.
5. Check ownership and eligibility before each bounded unit; stop issuing new sends after ownership loss or pause/cancel.
6. Drain or classify outstanding requests before handing the sender to another campaign.

Per-campaign concurrency and per-number rate limits are separate controls. Several requests within the one active campaign may be allowed; that does not authorize a second campaign to overlap.

## Pending decisions

Settle sender snapshots, authorization and credential resolution, behavior when the connection changes, preparation readiness, rate-limit scope, pause semantics, and whether backoff releases the sender. Decide whether test/manual sends must participate in the same ownership policy.

Do not hard-code provider throughput tiers from code comments. Meta's [overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview) was unavailable during this research; confirm the active account's current limits before rollout.

## Future verification

Plan same-number simultaneous starts, different-number independent progress, configuration change during a campaign, and manual/test sends during broadcast activity. Continue with [distributed locking](distributed-broadcast-locking.md).

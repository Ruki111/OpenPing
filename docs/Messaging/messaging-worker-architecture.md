# Messaging worker responsibilities and handoffs

Research date: **19 October 2026**. Group 4 design study. Boundaries below are conceptual and do not require one deployed service per responsibility.

## Current structure

The [API lifespan](../../api/main.py) starts the [RabbitMQ consumers and scheduler](../../api/modules/broadcasts/consumer.py) in the API process. The [creation controller](../../api/modules/broadcasts/controller.py) prepares recipients synchronously. The [sender](../../api/modules/broadcasts/sender.py) later performs provider calls. The [webhook controller](../../api/modules/webhooks/controller.py) processes callbacks and commits their effects in the request path.

These responsibilities can be separated incrementally. Moving code to another process requires loading the correct connection/settings and coordinating ownership across all instances; it is more than starting another loop.

## Proposed responsibilities

| Responsibility | Durable input | Completion boundary |
| --- | --- | --- |
| Campaign scheduling | Campaign ID, schedule, sender key | Campaign becomes eligible under the ordering policy. |
| Audience preparation | Campaign ID, selection revision | Bounded recipients/progress committed; final preparation state explicit. |
| Message sending | Eligible campaign/batch reference | Attempt outcomes committed; uncertain sends retained as uncertain. |
| Webhook receipt | Authenticated callback | Required durable receipt/inbox effects committed before acknowledgment. |
| Webhook processing, if decoupled | Durable inbox reference | Idempotent state updates and event handoff committed. |
| Analytics transfer | Durable event identity/version | Sink write and recoverable transfer progress recorded. |

A durable webhook inbox is an option; there is no such generalized inbox queue in the current code. Returning success after merely placing a callback in process memory risks loss on restart.

## Contracts to settle

Use IDs and versions in work payloads, re-read authorization/consent and cancellation state, and avoid passing provider credentials through queues. Define batch limits, heartbeat intervals, retry ownership, deadlines, and graceful shutdown for each responsibility. Do not let a broker retry policy and sender retry policy independently resend the same uncertain attempt.

Sender ownership must remain authoritative across worker processes. Concurrency within one campaign can improve throughput but is separate from allowing two campaigns for one number. Backpressure should protect API/database responsiveness when preparation or analytics falls behind.

For reliable database-to-broker handoff study [analytics ingestion](analytics-ingestion.md) and [Debezium's outbox pattern](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html). For broker completion boundaries see [RabbitMQ acknowledgments](https://www.rabbitmq.com/docs/confirms). These patterns inform options; they do not mandate those products.

## Pending decisions and future verification

Decide process topology, resource budgets, queue technology, observability, and which failures pause a campaign versus only one stage. Plan independent restarts, shutdown during an HTTP send, duplicate work, queue outage, callback backlog, and cancellation during preparation. No process split or application test is performed here.

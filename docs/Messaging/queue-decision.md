# Decision record: queue technology

Decision date: **19 October 2026**. Status: **accepted**. Implementation: **pending**.

## Decision

OpenPing will use **RabbitMQ** for messaging work, with the async Python client [`aio-pika`](https://aio-pika.readthedocs.io/). It replaces the current [PostgreSQL polling worker](../../api/modules/broadcasts/worker.py) as the job queue.

PostgreSQL stays the record of message state: campaigns, recipients, attempts, provider IDs and statuses. RabbitMQ carries only jobs. A job payload holds IDs, such as the campaign ID and sender `phone_number_id`. It never holds contact lists or credentials.

## Problem

Sending needs durable jobs, delayed retries, and crash recovery. Two campaigns using the same WhatsApp sender (`phone_number_id`) must never send at the same time. Different senders must be able to send in parallel.

## Options considered

| Option | Result | Reason |
| --- | --- | --- |
| PostgreSQL polling (current) | Rejected | Product decision to move job handling to a dedicated queue. |
| Redis | Rejected | Job durability depends on persistence and eviction settings. Delays, retries and recovery come from a library rather than Redis itself. |
| **RabbitMQ** | **Selected** | Durable queues, manual acknowledgments, redelivery, dead-lettering, and single active consumer cover the per-sender requirement directly. |
| Kafka | Rejected for jobs | It has no delayed jobs or per-message retry. It is heavy to operate. It may still be reconsidered for analytics event replay ([ClickHouse ingestion](analytics-ingestion.md)). |

## Topology

- **One send queue per sender:** `send.<phone_number_id>`. These are durable quorum queues with [single active consumer](https://www.rabbitmq.com/docs/consumers#single-active-consumer) enabled, so only one worker sends for a given number at any moment, across all processes. Campaigns on different numbers run in parallel.
- **Prefetch 1 on send consumers.** A sender works on one campaign job at a time, and campaigns for that number run in FIFO order.
- **Job = one campaign.** The consumer keeps the job unacknowledged while it sends, recording progress in PostgreSQL. It acknowledges the job when the campaign finishes. If a worker crashes, RabbitMQ redelivers the job to the next consumer, which resumes from the progress stored in PostgreSQL.
- **Delayed retries:** use fixed-delay retry queues (for example `retry.30s` and `retry.5m`) that have a message TTL and dead-letter back to the send exchange. Per-message TTL is not used, because a message expires only when it reaches the head of its queue.
- **Dead-letter queue:** jobs that exceed the retry limit go to `send.dead` for inspection.
- **Publish after commit:** campaign creation commits to PostgreSQL first, then publishes with [publisher confirms](https://www.rabbitmq.com/docs/confirms). If publishing fails, the campaign stays queued in PostgreSQL. A small reconciler re-publishes campaigns that are queued but were never confirmed.

## Failure contract

- **Delivery is at least once.** Any job can be delivered more than once.
- **Check before sending.** Before each provider send, the consumer checks the recipient's state and attempt history in PostgreSQL. A recipient with an accepted or uncertain attempt is never sent again blindly.
- **One retry policy.** Retries of a provider send are decided by the sender's retry policy. RabbitMQ redelivery only resumes a job; it is not a second retry policy.
- **Pause and cancel:** the consumer re-reads the campaign status between batches.

## Known limits

- **Consumer timeout.** RabbitMQ closes a channel when a delivery stays unacknowledged longer than its consumer timeout (30 minutes by default in recent versions). A large campaign takes longer than that, so the send queues need a raised or disabled consumer timeout. Check how to set it on the RabbitMQ version that is deployed.
- **Queue count.** There is one queue per sender. That is fine for tens or hundreds of numbers; check broker limits if the count reaches thousands.
- **One more service** to deploy, monitor and back up.

## Rollout

1. Add RabbitMQ to deployment and `aio-pika` to the API dependencies.
2. Publish a job when a broadcast is created.
3. Replace the polling loop with per-sender consumers.
4. Run the [sender concurrency checks](sender-concurrency-testing.md): two campaigns on the same number, crash during a send, and redelivery.

**Rollback:** the `QUEUED` and `run_after` columns stay until the RabbitMQ path is verified, so the polling worker can be re-enabled.

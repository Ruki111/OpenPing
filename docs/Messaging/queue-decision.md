# Decision record: queue technology

Decision date: **19 October 2026**. Status: **accepted**. Implementation: **done in development** (`BROADCAST_QUEUE=rabbitmq`); the production Compose file includes RabbitMQ but has not been deployed (no server available).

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

## As built

- **Code:** [`queue.py`](../../api/modules/broadcasts/queue.py) publishes jobs, and [`consumer.py`](../../api/modules/broadcasts/consumer.py) holds the consumers and the scheduler.
- **Consumers:** one consumer for every number with an unfinished broadcast, plus the connected number.
- **Sending number:** each broadcast sends from the number snapshotted at create (`broadcasts.phone_number_id`). A number other than the connected one is checked against the WABA once, before sending.
- **Publishing:**
  - create and Resume publish immediately;
  - every 15 seconds the scheduler publishes due broadcasts that RabbitMQ does not already hold a job for (`broadcasts.published_at`). This covers schedules, rate-limit backoffs, failed publishes, and expired leases;
  - a job that could not run because its number was busy, or that errored before the claim, is marked for the next tick.
- **Per-number rule in PostgreSQL too:** the claim takes a per-number advisory lock. It refuses to start while another broadcast on the number holds a live lease, or holds the number through a rate-limit backoff (`sender_hold`). A throttled broadcast therefore resumes before anything queued behind it.
- **Lease:** 60 seconds, kept fresh by a heartbeat every 15 seconds regardless of chunk duration. A hard-killed worker's broadcast is resumed by another worker after about 60–75 seconds. Recipients left `IN_FLIGHT` are never resent automatically.
- **Graceful shutdown:** SIGTERM cancels the running job, which:
  - records the sends that came back;
  - returns never-started sends to `PENDING`;
  - leaves only mid-request sends `IN_FLIGHT`;
  - requeues the broadcast at once. The unacked job goes straight to the next consumer.
- **Older broadcasts:** at startup, unfinished broadcasts without a number get the connected one.
- **Verification:** [`test_broadcast_consumer.py`](../../api/test_broadcast_consumer.py) has 38 checks against real PostgreSQL and RabbitMQ, with Meta stubbed. It covers:
  - same-number exclusion, through RabbitMQ and through PostgreSQL alone;
  - parallel numbers, each sending from its own number;
  - a number outside the WABA;
  - duplicate jobs;
  - scheduling;
  - rate-limit hold and ordering;
  - SIGKILL recovery in real time;
  - SIGTERM handoff;
  - backfill of older broadcasts;
  - dead-lettering;
  - a broker outage.
- **Live runs, 19 October 2026:** `hello_world` broadcasts through RabbitMQ to a real recipient. The webhook moved them to `READ`.
- **Not verified:** real sending from two numbers. The WABA has only one number.

**Rollback:** set `BROADCAST_QUEUE=polling`. The polling worker uses the same claim, lease, hold and handoff rules.

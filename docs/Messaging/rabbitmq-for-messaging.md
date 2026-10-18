# RabbitMQ for messaging work distribution

Research date: **19 October 2026**. Group 4 study guide. RabbitMQ remains an option; no exchanges, queues, or consumers are created.

## Core model

Publishers send messages through exchanges, bindings route them to queues, and consumers receive queued work. Routing can separate preparation, sending, callbacks, and analytics without putting the whole audience inside each message.

RabbitMQ's [acknowledgment and confirmation guide](https://www.rabbitmq.com/docs/confirms) distinguishes publisher confirms from consumer acknowledgments. A confirm reports broker acceptance; an acknowledgment reports completion of the consumer's handling boundary. They do not acknowledge each other, and neither confirms WhatsApp delivery. Lost confirmations or consumer crashes can require replay, so handlers still need durable idempotency.

Use manual consumer acknowledgment after the defined database effects are committed. If a send succeeded externally but its outcome could not be saved, ordinary redelivery must not blindly send again. Preserve the uncertain attempt for the chosen reconciliation policy.

## Durability and ordering

The [queue guide](https://www.rabbitmq.com/docs/queues) explains durable queues, message persistence, and ordering caveats. Queue durability and message persistence are separate settings. Multiple consumers, requeueing, and priorities can change the order observed by the application; FIFO enqueueing is not strict sequential completion.

[Quorum queues](https://www.rabbitmq.com/docs/quorum-queues) offer a replicated queue model whose availability and performance depend on topology and quorum. Decide whether that operational cost is justified. Broker prefetch bounds unacknowledged deliveries but does not itself enforce the provider's per-number rate limit.

## Retries and dead letters

Study [dead-letter exchanges](https://www.rabbitmq.com/docs/dlx) for rejected, expired, or otherwise dead-lettered messages. A dead-letter destination is not a complete retry policy. Define retry delay, attempt budget, reason classification, replay controls, and the reliability guarantees of the actual dead-letter configuration. Avoid a rapid reject/requeue loop that repeatedly hammers Meta.

## OpenPing options and decisions

One candidate publishes bounded task references after a PostgreSQL outbox commit. Separate consumers can load the authoritative campaign state, acquire sender ownership, and process a bounded unit. Alternatively, an external broker might be unnecessary if improving the existing worker satisfies the workload.

Decide routing keys, queue topology, task granularity, acknowledgment timeout, retry ownership, sender serialization, monitoring, and backup/recovery responsibilities. One queue per phone number is an option to evaluate, not a default requirement; its operational overhead grows with sender count.

## Future verification plan

Plan lost publisher confirms, broker restart, consumer failure before and after database commit, redelivery after external acceptance, dead-letter replay, and concurrent campaigns for one sender. Confirm the actual deployed RabbitMQ version before copying settings from rolling documentation.

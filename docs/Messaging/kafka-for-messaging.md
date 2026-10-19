# Kafka for messaging events and replay

Research date: **19 October 2026**. Group 4 study guide. Kafka is not selected or deployed. References use the versioned Kafka 4.1 documentation as a study baseline.

## Understand the log model

Kafka retains records in partitioned topics. Consumers track offsets and consumer groups divide partitions among members. Retention allows later consumers or rebuilds to replay data; completing a consumer's work does not remove a record as in a traditional task queue.

The [Kafka design documentation](https://kafka.apache.org/41/design/design/) explains partition ordering, delivery semantics, and transactional processing. Ordering is scoped to a partition. A stable sender key can route one sender's records together, but parallel work inside a consumer and partition reassignment still need application coordination. A partition is not automatically a lease protecting all external sends for that sender.

Kafka's idempotent producer and transactions address particular Kafka-side duplication/processing boundaries. They do not make an HTTP send to Meta exactly once or atomically combine that send with a PostgreSQL commit.

## Potential OpenPing use

Kafka could distribute durable message events to analytics, audit, and other independent consumers when replay and sustained event volume justify it. It may be less convenient for delayed send jobs: delayed retries, per-number scheduling, and campaign cancellation need additional application design rather than assuming a generic broker feature solves them.

Example: an analytics consumer replays delivery events to rebuild a report. That replay must not feed the same records into an outbound sender and resend messages. Distinguish fact topics from command/work topics, access permissions, and consumer responsibilities.

## Operations and failure handling

Study [basic operations](https://kafka.apache.org/41/operations/basic-kafka-operations/) for topic/partition management and offset-related administration. Document retention, replication, disk growth, consumer lag, schema evolution, partition counts, rebalancing, and recovery. Partition count affects concurrency and key distribution; changes require explicit ordering analysis.

If PostgreSQL records a domain change, an outbox or CDC handoff is still needed to publish it reliably. Committing an offset before the database effect can lose work; committing afterward can replay work following a crash. The sink must tolerate that replay.

## Pending decisions and future checks

Determine whether OpenPing needs independently replayable event consumers, what ordering scope is required, and whether the team can operate Kafka. Compare it with a smaller outbox relay or other queue before adding infrastructure.

Later check consumer crashes around offset commits, duplicate events, rebalance during processing, replay rebuilds, and retention expiry while a consumer is behind. No throughput claim or external-send guarantee is made by this guide.

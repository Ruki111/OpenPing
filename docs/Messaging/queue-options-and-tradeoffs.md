# Queue options and selection criteria

Research date: **19 October 2026**. Group 4 comparison study. **Decision: RabbitMQ**, recorded in [queue-decision.md](queue-decision.md). This document is the background comparison.

## Compare against the existing worker

OpenPing's worker at the time (since replaced by [RabbitMQ](queue-decision.md)) polled PostgreSQL every five seconds when idle and processed one campaign at a time per process. The [sender](../../api/modules/broadcasts/sender.py) uses a five-minute broadcast lease and chunks of 50 recipients with configurable send concurrency. Those are current settings, not demonstrated capacity limits.

| Option | Natural role | Additional design or operations to evaluate |
| --- | --- | --- |
| PostgreSQL polling | Durable jobs close to operational state, schedules and claims | Query/index cost, pool pressure, lease ownership, notification/poll latency, sender serialization. |
| Redis with a queue protocol/library | Delayed jobs and distributed workers, depending on the library | Persistence/failover, memory/eviction, atomic database handoff, selected Python integration. |
| RabbitMQ | Routed work queues with acknowledgments and broker flow control | Broker topology, retry/dead-letter policy, duplicate-safe consumers, durable database handoff. |
| Kafka | Retained events, independent consumers, replay | Partition and offset design, consumer lag, disk/retention, delayed-job machinery, operational expertise. |

This table is an engineering comparison, not a benchmark ranking. No option removes Meta's throughput limits, fixes synchronous audience preparation by itself, or makes provider sends exactly once.

## Selection worksheet

Collect expected campaigns per hour, sender count, active recipients, event volume, schedule precision, backlog duration, retry patterns, and required independent consumers. Measure the current worker before assigning a score.

For each option document:

1. Workload fit: commands, facts, or both; task granularity and ordering scope.
2. Correctness: claim ownership, idempotency, handoff, and uncertain external outcomes.
3. Recovery: restart, failover, poison work, replay, pause/cancel, and data loss objectives.
4. Capacity: bounded memory, disk/backlog growth, database pressure, and rate controls.
5. Operations: deployment, monitoring, upgrades, language/client support, and cost.

Agree evaluation weights before comparing. A seven-million-contact campaign is not alone evidence that Kafka, RabbitMQ, or Redis is required.

## Primary reading

Use the detailed [Redis](redis-queues.md), [RabbitMQ](rabbitmq-for-messaging.md), and [Kafka](kafka-for-messaging.md) guides and their official sources. PostgreSQL's [SELECT locking documentation](https://www.postgresql.org/docs/current/sql-select.html) explains `SKIP LOCKED`, including its queue-related use and inconsistent-view caveat.

## Output expected before implementation

Produce a short decision record with measured requirements, options rejected and why, the selected topology, failure contract, rollout/rollback plan, and remaining risks. Until that review occurs, retaining and improving the existing worker remains an option, not a predetermined final choice. Any benchmark or failure-injection work belongs to a later implementation/verification phase.

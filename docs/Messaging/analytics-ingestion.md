# Reliable PostgreSQL-to-analytics ingestion

Research date: **19 October 2026**. Group 3 study guide. No ingestion technology is selected or configured.

## The failure to avoid

Suppose a callback updates PostgreSQL and then an independent ClickHouse write fails. Retrying the whole callback may repeat some effects; acknowledging it may lose the analytical event. The design needs a durable handoff rather than two unrelated writes that are assumed to be atomic.

## Options to study

| Approach | Benefits | Questions and operational cost |
| --- | --- | --- |
| Transactional outbox with a polling relay | Application state and event committed together; explicit domain events. | Relay claims, backlog, cleanup, replay, and duplicate-safe sinks. |
| CDC over operational tables | Captures committed database changes without adding an event write to each code path. | Deriving domain meaning, schema changes, initial snapshots, replication permissions, WAL retention. |
| Outbox captured by CDC | Explicit event contract with a log-based handoff. | Both event modeling and connector operations must be maintained. |

[Debezium's outbox documentation](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html) illustrates event IDs and aggregate keys. It is a reference implementation, not a requirement to introduce Kafka. PostgreSQL's [logical decoding concepts](https://www.postgresql.org/docs/16/logicaldecoding-explanation.html) explain restart/replay behavior and replication-slot resource implications.

## Proposed reliability contract

1. Commit a state change and a durable event identity together, if using an outbox.
2. Transfer bounded batches without changing event IDs across retries.
3. Acknowledge relay progress only after the chosen sink confirms the write under its documented durability settings.
4. Expect a crash after sink acceptance but before relay acknowledgment to cause replay. Make the analytical result correct under that replay.
5. Track source progress, oldest untransferred age, failures, and sink watermark. Reconcile against the source at a defined boundary.

Do not advance a naïve `MAX(id)` checkpoint over potentially uncommitted outbox rows: ID allocation order is not commit order. A polling design can track delivery per row with recoverable claims; a CDC design can use its documented commit-log position. Choose and document the actual protocol.

## Current OpenPing and open decisions

The [receipt handler](../../api/modules/broadcasts/delivery.py) writes operational state only. An event/outbox path would need integration in every relevant committed state transition, including sender outcomes, consent changes if required, and preparation progress if reported analytically.

Settle event schema/versioning, ordering scope, poison-event handling, backpressure, replay authorization, deletion propagation, and reconciliation ownership. For a replacement-based ClickHouse design, inspect [ReplacingMergeTree](https://clickhouse.com/docs/engines/table-engines/mergetree-family/replacingmergetree): background replacement alone does not guarantee immediately correct counts.

## Future verification plan

Plan rollback before source commit, relay crash before/after sink acceptance, repeated batches, sink outage, out-of-order versions, incompatible schema, and full rebuild. Verify both final metrics and bounded backlog/resource use. No relay or connector is started here.

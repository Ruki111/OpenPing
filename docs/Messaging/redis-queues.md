# Redis queues: primitives and job libraries

Research date: **19 October 2026**. Group 4 study guide. Redis is not added to OpenPing by this work.

## Understand what Redis supplies

Redis data structures can support work distribution, but delayed jobs, retries, scheduling, and safe recovery depend on the selected protocol or library. Do not assume that choosing Redis automatically chooses a complete job system.

In Streams, [XREADGROUP](https://redis.io/docs/latest/commands/xreadgroup/) distributes entries to consumers in a group and tracks pending deliveries. [XACK](https://redis.io/docs/latest/commands/xack/) acknowledges handling within that group; acknowledgment is distinct from deleting the retained stream entry. [XAUTOCLAIM](https://redis.io/docs/latest/commands/xautoclaim/) can transfer eligible idle pending entries to a recovering consumer. Select an actual Redis version before relying on newer command options.

If a worker sends to Meta and crashes before acknowledging the queue entry, recovery can deliver the work again. The handler must consult durable logical-message/attempt state before issuing another provider request. Stream recovery cannot determine whether an external send succeeded.

## Library-level features

BullMQ is one reference for job-system concepts. Its [retry documentation](https://docs.bullmq.io/guide/retrying-failing-jobs) describes configured attempts, fixed/exponential backoff, and jitter. Treat it as an example, not an automatic choice for this Python API. Verify the selected client's language support, feature parity, maintenance, compatibility, and failure semantics.

Delayed work also needs a recoverable schedule, bounded attempts, concurrency/rate control, and a policy for jobs whose lock expires during processing. Job-key retention determines how long queue-level deduplication remains effective.

## Durability and operations

Study [Redis persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/) before promising lossless queued work. Snapshotting and append-only logging have different recovery and write-cost tradeoffs. Document persistence, replication/failover, eviction, memory capacity, and retained stream/job cleanup for the intended deployment.

A queue sharing a cache's eviction policy can lose work unexpectedly. A large retained queue also needs realistic memory accounting; recipient records can stay in PostgreSQL while Redis carries bounded task references.

## OpenPing integration questions

How is campaign creation committed with enqueueing? An outbox is one candidate. Does Redis store authoritative job state or only wake up workers whose source of truth is PostgreSQL? Where is per-number ownership enforced? How does a Redis restart interact with a database claim? These remain pending decisions.

## Future verification plan

Plan restart/failover under the chosen durability settings, recovery of pending entries, duplicate delivery after a provider send, delayed jobs after downtime, and sustained memory/backlog growth. Compare results with the current PostgreSQL worker before adopting another service.

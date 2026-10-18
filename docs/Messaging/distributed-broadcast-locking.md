# Distributed sender ownership, leases, and recovery

Research date: **19 October 2026**. Group 5 design study. No locking mechanism is selected or changed.

## Existing claim versus required ownership

The [sender](../../api/modules/broadcasts/sender.py) conditionally claims a broadcast and treats a `SENDING` row with an old heartbeat as reclaimable after five minutes. Its heartbeat and finish conditions check broadcast status, without a unique worker ownership token. This protects many ordinary races but is not a complete sender-wide ownership/fencing protocol.

A slow or paused process can outlive a lease and later resume. Expiry alone does not prove that process has stopped sending. A replacement worker must not assume a stale heartbeat means there are no outstanding HTTP requests.

## Options to compare

| Approach | What to investigate |
| --- | --- |
| PostgreSQL sender row with lease | Atomic owner/token updates, renew/release conditions, database time, recovery and observability. |
| PostgreSQL advisory lock | Session versus transaction lifetime, dedicated connection ownership, pooling, connection loss, mapping string IDs to keys. |
| Serialized queue consumer per sender/shard | Reassignment protocol, multiple deployments, stale consumers, and independent-number fairness. |
| Redis-based lock | Unique ownership token, expiry assumptions, conditional release, failover behavior, and database coordination. |

PostgreSQL's [locking reference](https://www.postgresql.org/docs/16/explicit-locking.html) distinguishes session advisory locks from transaction advisory locks. A transaction lock is released at commit, so it cannot protect a multi-commit campaign without another ownership protocol. A session lock needs an intentionally managed connection; ordinary pooled sessions are not a safe implicit owner.

Redis's [distributed-lock documentation](https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/) explains unique lock values and conditional release. Read its timing and failure assumptions before using it for a strict exclusion requirement. Neither adding a TTL nor setting one local semaphore solves cross-process ownership.

## Candidate ownership protocol

Persist sender key, campaign ID, random owner token, generation, and lease expiry. Acquire ownership atomically; renew, release, checkpoint, and finish only while that token/generation still matches. Prevent an old worker from overwriting a new worker's database progress. Acquire related locks in one documented order.

A monotonic generation can fence writes only where the receiver checks it. Meta does not become fenced merely because OpenPing includes a generation in its database. A process can lose a lease between checking it and issuing an HTTP request. Strict no-overlap recovery therefore needs a considered send boundary, request deadlines, shutdown/drain behavior, and a recovery quarantine or other serialization mechanism. State the actual guarantee and its assumptions; do not promise unconditional exclusion from a lease sketch.

## Pending decisions and future verification

Choose recovery safety versus availability, lease/heartbeat values, handling of indefinitely paused workers, and sender handoff after uncertain attempts. Plan database loss, stalled heartbeats, process suspension past expiry, old-worker resumption, and attempted stale release. No locks are acquired or failure tests executed here. See the [concurrency plan](sender-concurrency-testing.md).

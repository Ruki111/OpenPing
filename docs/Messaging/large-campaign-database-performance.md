# Large-campaign database parameters and query planning

Research date: **19 October 2026**. Group 6 study guide. Query and index changes remain pending; no performance benchmark is reported.

## Driver limits and server limits differ

PostgreSQL 16 documents a [65,535 query-parameter limit](https://www.postgresql.org/docs/16/limits.html). The [asyncpg 0.31.0 source](https://github.com/MagicStack/asyncpg/blob/v0.31.0/asyncpg/protocol/prepared_stmt.pyx#L129-L132) checks for more than 32,767 query arguments. Confirm the actual installed driver/server versions during implementation; the API's dependency declaration permits versions beyond that baseline.

The existing [README evidence](README.md#findings-verified-on-2026-10-19) reports 32,767 selected IDs plus the owner binding expanding to 32,768 arguments. The phone opt-out query has the same issue with a non-null WABA binding. Count **all** statement parameters, not just audience size. A driver rejection fails the operation; it does not itself demonstrate a server crash.

## Options for bounded selection

| Approach | Tradeoff to examine |
| --- | --- |
| Bounded `IN` batches | Simple, but batch size must leave room for every other bound field. |
| Database-side joins/subqueries | Avoids round-tripping a huge ID list; requires correct scope and indexes. |
| Staging table with a selection/job key | Supports large imported selections and replay; needs ownership, lifecycle, and cleanup. |
| Typed array parameter with an appropriate query | Reduces bind count but not payload size, memory, planning, or correctness concerns. |

Large multi-row inserts can also exceed argument limits: fields per row multiply the batch's parameters. Do not choose an insertion batch size solely from the contact-read boundary.

## Candidate query paths to review

Read [current indexes and initialization](../../api/modules/db/session.py). Review pending-recipient claims by campaign/status/ID; due-campaign selection; sender queue access; provider-ID receipt lookup; owner-scoped contact selection; opt-out matching; status aggregation; and paginated recipient reads.

Propose composite or partial indexes from actual predicates, then inspect plans. PostgreSQL's [multicolumn index guide](https://www.postgresql.org/docs/16/indexes-multicolumn.html) explains ordering considerations. Seven million rows with one dominant campaign/status can have a different plan from a small uniformly distributed dataset.

## Measure safely later

[EXPLAIN documentation](https://www.postgresql.org/docs/16/using-explain.html) explains plan estimates and actual execution statistics. `EXPLAIN ANALYZE` executes its statement; run mutating or expensive checks only in the intended isolated environment. Collect actual/estimated rows, buffers, sorts/spills, lock time, I/O, and pool waits.

Pending decisions include query shape, insert/read batch sizes, migration/index rollout, maintenance needs, and storage budgets. Later test parameter boundaries for both selected contacts and opt-out checks, representative query distributions, and concurrent send/report workloads. No indexes or SQL queries are applied by this guide.

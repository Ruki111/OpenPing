# Bounded and resumable audience preparation

Research date: **19 October 2026**. Group 6 design study. Preparation is still synchronous in current OpenPing; this guide proposes options.

## Current problem

The [creation controller](../../api/modules/broadcasts/controller.py) loads all candidate contacts and builds a recipient list in memory before committing. Preparation therefore grows with audience size inside the API request. Moving only provider sends to a worker does not fix that path.

## Candidate background workflow

1. Validate a compact selection and persist a campaign/preparation reference promptly. A `PREPARING` state would be new behavior, not an existing state.
2. Claim one preparation revision with recoverable ownership, then resolve the chosen membership contract.
3. Select a bounded batch or insert directly from a database-side selection. Scope every query to the authorized owner/account.
4. Normalize and deduplicate according to [the campaign-wide identity rule](audience-deduplication-and-consent.md), applying appropriate consent exclusions.
5. Commit recipient writes and progress together. Replaying that batch must neither duplicate recipients nor skip unfinished work.
6. Finish preparation explicitly or store a recoverable failure. Expose counts and a sanitized reason without making the client hold the request open.

Batch memory must stay proportional to batch size, not to total audience size. A campaign-wide Python set still grows to millions of entries even if the input iterator is batched. Use durable uniqueness/staging where needed.

## Database approaches to compare

[PostgreSQL INSERT](https://www.postgresql.org/docs/16/sql-insert.html) supports query-driven insertion and conflict handling. [Bulk-population guidance](https://www.postgresql.org/docs/16/populate.html) discusses bulk loading. Database-side insertion avoids millions of ORM instances, but one huge transaction can still create long locks, WAL bursts, and expensive recovery. Compare it with bounded staging and insertion.

For read-and-transform batches, SQLAlchemy's [large-result-set guidance](https://docs.sqlalchemy.org/en/20/orm/queryguide/api.html#fetching-large-result-sets-with-yield-per) explains buffered iteration; calling `.all()` defeats the intended memory bound. Verify the selected async result/session API before implementing it.

## Progress and crash semantics

Persist campaign revision, cursor/range, batch identity, counts, heartbeat, and error state as appropriate. Advance progress only with the matching successful write commit. A lost acknowledgment after commit should cause a safe replay, not a new membership evaluation that changes the audience silently.

Decide whether sending waits for complete preparation or can consume prepared recipients. Streaming preparation requires the sender to distinguish "no pending rows yet" from "preparation finished"; otherwise it may declare completion prematurely.

## Pending decisions and future checks

Settle batch size from measurements, ownership, snapshot behavior, pause/cancel cleanup, batch errors, resumption, and eligibility checks. Later interrupt before and after each commit, inject duplicates across batches, and cancel mid-preparation. No worker, job state, or database write is implemented here.

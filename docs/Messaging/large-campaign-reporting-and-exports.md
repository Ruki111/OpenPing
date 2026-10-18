# Bounded reporting and exports for large campaigns

Research date: **19 October 2026**. Group 6 design study. Streaming exports and analytical counters are not implemented here.

## Current bottlenecks

The [controller](../../api/modules/broadcasts/controller.py) computes grouped recipient counts from PostgreSQL. Detail reads are paginated, but export loads all recipient rows with `.all()`, builds a complete `StringIO` CSV, and returns its contents. Both the row collection and output buffer grow with audience size.

Changing only the HTTP response type would leave the database materialization problem intact. Both reading and serialization must be bounded.

## Reporting options to compare

| Approach | Benefit | Correctness or freshness question |
| --- | --- | --- |
| Group current recipient rows on demand | Directly reflects operational state. | Cost and contention at target scale. |
| Cached campaign summaries | Faster repeated views. | Invalidation and displayed freshness. |
| Transactional summary updates | Fast reads. | Duplicate/reordered callbacks must apply each state delta once. |
| Analytical projection | Flexible historical scans. | Ingestion lag, replay deduplication, and reconciliation. |

Follow [reporting definitions](campaign-reporting.md): exclusive current-state counts differ from cumulative delivered/read metrics. Do not count callbacks as recipients or equate `COMPLETED` with delivery success.

## Candidate export design

Read ordered bounded batches or use a suitable server-side result stream; write CSV incrementally or create an asynchronous export artifact. FastAPI's [StreamingResponse documentation](https://fastapi.tiangolo.com/advanced/custom-response/#streamingresponse) describes incremental HTTP output. SQLAlchemy's [large-result guidance](https://docs.sqlalchemy.org/en/20/orm/queryguide/api.html#fetching-large-result-sets-with-yield-per) explains why collecting all results defeats bounded iteration.

Streaming can hold a database connection/transaction for a long time when the client is slow. An asynchronous export may instead use a bounded job and an expiring downloadable object. Choose based on report consistency, file size, deployment timeouts, and operational resource budgets.

Use stable pagination ordering. PostgreSQL's [LIMIT/OFFSET guide](https://www.postgresql.org/docs/16/queries-limit.html) notes that skipped rows still cost work and ordering must be defined. Keyset pagination is a candidate for deep scans, but it does not by itself freeze statuses while callbacks are updating them.

## Pending decisions and future verification

Specify report/export cutoff time, whether a consistent snapshot is required, output fields, authorization, cancellation, file expiry, and behavior if a client disconnects. Avoid carrying database sessions beyond their valid lifetime inside response iterators.

Later measure peak memory and connection occupancy with slow clients, large files, parallel exports, and delivery updates. Verify no skipped/duplicated rows, exact totals under the chosen consistency contract, and owner isolation. No export is generated or capacity claim established here.

# Operational and analytical database responsibilities

Research date: **19 October 2026**. Group 3 design study. Final allocation and ClickHouse adoption remain pending.

## Separate correctness from reporting convenience

The proposed baseline keeps send eligibility and current delivery reconciliation in the operational database. Analytics can lag, be replayed, or be rebuilt; none of those conditions should trigger duplicate sends or bypass an opt-out. This is an OpenPing design proposal rather than a requirement imposed by Meta.

## Candidate responsibility map

| Data or operation | Candidate authority | Reason |
| --- | --- | --- |
| Owner/account and sender association | PostgreSQL | Used to authorize and route work. |
| Campaign definition and audience membership | PostgreSQL | Needs durable identity and resumable preparation. |
| Consent and opt-outs | PostgreSQL | Must be checked on the sending path. |
| Recipient state, attempts, provider-ID correlation | PostgreSQL | Required for retries and callback reconciliation. |
| Sender claims, leases, and campaign ordering | PostgreSQL or a selected coordination system | Must be authoritative across workers. |
| Durable application events awaiting transfer | PostgreSQL outbox, if selected | Couples event creation with the operational commit. |
| Historical aggregates and cross-campaign trends | PostgreSQL initially; ClickHouse candidate | Depends on measured query cost and freshness needs. |

Current authority is PostgreSQL, as shown in [session setup](../../api/modules/db/session.py) and [broadcast models](../../api/modules/broadcasts/model.py). No table in this guide is created by the documentation.

## Failure behavior to design

If analytics is unavailable, sending and opt-out enforcement should continue within agreed operational resource limits. Analytics lag should be visible. If the transfer backlog threatens PostgreSQL disk capacity, define an explicit degrade/pause policy rather than silently dropping events.

Avoid writing independently to two databases in the request path and assuming both writes will succeed together. A transaction in PostgreSQL does not automatically encompass ClickHouse. Compare an outbox relay with CDC in [analytics ingestion](analytics-ingestion.md).

Analytical results should state an ingestion watermark. Reconcile against operational data at the same cutoff: comparing live PostgreSQL counts with delayed ClickHouse counts can report a false discrepancy. A rebuilt projection must use the same state-reduction rules as the operational model.

## Evidence and pending decisions

PostgreSQL's [transaction model](https://www.postgresql.org/docs/16/tutorial-transactions.html) supports the local atomicity boundary. ClickHouse's [MergeTree behavior](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree) explains the different storage/query model. Neither source chooses an architecture for OpenPing.

Agree on freshness budgets, query workloads, recovery objectives, ownership of each write, and behavior during prolonged ingestion failure. Later verify analytics outages do not alter eligibility, and compare both stores after a controlled replay. These are future checks only.

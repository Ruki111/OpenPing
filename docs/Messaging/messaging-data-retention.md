# Messaging retention and deletion planning

Research date: **19 October 2026**. Group 3 study guide. Durations and deletion policies remain pending; this document creates no scheduled cleanup.

## Retain according to purpose

Current send safety, troubleshooting, aggregate reporting, and consent evidence have different lifetimes. Deleting a receipt or deduplication key too early can make a late callback impossible to reconcile. Keeping full callback bodies forever is not necessary merely to count delivery outcomes.

The current [models](../../api/modules/broadcasts/model.py) and [database initialization](../../api/modules/db/session.py) do not define a messaging retention scheduler. Do not assume deleting a contact removes campaign snapshots or downstream analytics.

## Proposed policy worksheet

| Data class | Purpose and decision required |
| --- | --- |
| Current recipient state and provider mapping | Keep through the supported reporting, callback, and reconciliation windows; decide archival access. |
| Attempts and error summaries | Diagnose retries and uncertainty; separate useful structured fields from sensitive response details. |
| Raw callbacks or incoming content | Define a narrow operational need, access policy, and expiry independently from event metadata. |
| Consent evidence and suppression records | Preserve the ability to honor requests; ensure cleanup cannot accidentally make a suppressed person eligible. |
| Outbox and deduplication identities | Keep until transfer/replay and reconciliation obligations are met; define consumer replay limits. |
| Analytical events and aggregates | Decide whether aggregates can outlive detailed events and how deletion requests propagate. |
| Exports, backups, and logs | Include downloadable copies and recovery data in the policy, with documented expiry/access. |

No arbitrary 30/90/365-day duration is selected here. Set durations from product needs, actual callback/replay contracts, and the applicable data-handling requirements.

## Mechanisms to study

PostgreSQL [partitioning](https://www.postgresql.org/docs/16/ddl-partitioning.html) can make time-based archival/deletion more manageable, but partition keys interact with uniqueness and foreign-key design. Compare it with bounded cleanup jobs before adopting it.

ClickHouse [TTL](https://clickhouse.com/docs/guides/developer/ttl) supports expiry and rollups, but expiration is applied through background merges rather than immediate deletion at the exact deadline. A user-facing deletion promise needs a separate, verified process where that timing is insufficient.

Meta's [Business Messaging Policy](https://business.whatsapp.com/policy) is a primary reference for handling messaging information. This guide does not derive a universal storage duration from it.

## Pending decisions and future verification

Define data owners, duration per class, deletion propagation, backup expiry, exception handling, and audit evidence. Plan checks for a late callback after archival, suppression surviving cleanup, outbox cleanup during an outage, and deleted data not reappearing during replay or restore. No records are deleted by this work.

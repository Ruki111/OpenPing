# Candidate messaging schemas

Research date: **19 October 2026**. Group 3 design study. This is a conceptual schema, not a migration or an approved final design.

## Existing tables and gaps

Read [broadcast models](../../api/modules/broadcasts/model.py), [contacts](../../api/modules/contacts/model.py), and [connection settings](../../api/modules/whatsapp/model.py). Existing recipients combine logical-message state with the latest attempt outcome. Existing receipts retain one reduced result per provider message ID. Campaigns store WABA but do not snapshot `phone_number_id`; the deployment connection stores that number identity.

There is no complete attempt journal, general incoming-message table, analytical event stream, or per-number scheduling entity in those models.

## Operational schema candidates

| Entity | Candidate fields and invariants |
| --- | --- |
| Campaign | Owner/account, immutable sender identity, template snapshot, schedule, work status, preparation revision and progress. |
| Recipient/logical message | Campaign, source contact reference, canonical destination, current state/version; unique campaign + destination if that is the chosen audience rule. |
| Send attempt | Logical message, attempt ID/number, endpoint/version, timestamps, result category, provider ID, sanitized errors and next retry. |
| Delivery observation | Stable event identity, provider ID, account, status, provider time, receive time, and retained diagnostic fields. |
| Delivery projection | Current reduced state/version keyed by provider message identity; supports callbacks arriving before sender persistence. |
| Incoming message | Account/receiving number, provider ID, sender, type, timestamps, optional contact/reply association. |
| Sender schedule | Sender key, active campaign, owner token, generation/lease fields, and deterministic waiting order. |
| Outbox event | Event ID, aggregate ID/version, type, payload version, timestamp, transfer progress if using a polling relay. |

State constraints, foreign keys, and uniqueness need explicit null/deletion semantics. A nullable contact reference alone does not implement `ON DELETE SET NULL`. Plan migrations and historical backfills instead of assuming model declarations update existing tables automatically.

## Analytical schema candidates

An event fact could include event ID, account, sender ID, campaign ID, logical-message ID, attempt ID, provider ID, event type, event time, received time, ingestion time, error category, and schema version. Keep raw phone numbers and message bodies out unless a defined analytical need justifies them.

Candidate access paths include `(account, campaign, event time)` for campaign reports and `(account, sender, event time)` for sender trends. A latest-state projection needs a stable message identity and monotonic application version. Keep its semantics distinct from append-only history. Define latency using corresponding attempt/provider timestamps; do not mix unrelated clock domains without qualification.

## Sources and pending review

Study PostgreSQL [constraints](https://www.postgresql.org/docs/16/ddl-constraints.html), [conflict handling](https://www.postgresql.org/docs/16/sql-insert.html), and ClickHouse [replacement semantics](https://clickhouse.com/docs/engines/table-engines/mergetree-family/replacingmergetree). The entity choices are project proposals inferred from the checklist and current code.

Before implementation settle identifiers, sender ownership, deletion behavior, event versions, historical migration, and query patterns. Later verify uniqueness races, referential integrity, migration compatibility, duplicate-event replay, and tenant isolation. No DDL is executed here.

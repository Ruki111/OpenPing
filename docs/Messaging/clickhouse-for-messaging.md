# ClickHouse for messaging analytics

Research date: **19 October 2026**. Group 3 study guide. ClickHouse is an option under study, not an installed messaging dependency or a selected architecture.

## What problem it could solve

Operational questions ask whether one message can be sent now. Analytical questions scan many messages: delivery latency by sender, failure rate by template, or daily campaign volume. A column-oriented analytical store is worth evaluating when those scans interfere with transactional work or reporting requirements exceed the current database's measured capacity.

ClickHouse's [MergeTree reference](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree) describes sorted data parts, sparse indexing, and background merges. Choose sort keys for actual filters and grouping patterns; they are not relational uniqueness constraints.

## Event data versus latest state

An event table can retain observations such as accepted, delivered, and read, with stable event IDs and provider/ingestion timestamps. A latest-state table instead projects one current result per message. Both are useful, but counting raw observations as unique recipients produces incorrect campaign totals.

[ReplacingMergeTree](https://clickhouse.com/docs/engines/table-engines/mergetree-family/replacingmergetree) removes rows sharing its sorting identity during merges, optionally choosing by version. This is not immediate uniqueness enforcement. Queries that require a correct latest state need an explicit strategy such as version-aware aggregation or appropriate `FINAL` usage, evaluated for cost.

[Incremental materialized views](https://clickhouse.com/docs/materialized-view/incremental-materialized-view) process inserted blocks. Do not assume a later replacement or correction to source history automatically reverses an aggregate already produced from an earlier insert. Duplicate-safe inputs and correction handling must be part of the design.

## Current OpenPing position

The [API dependency list](../../api/pyproject.toml) and [database setup](../../api/modules/db/session.py) use PostgreSQL, with no ClickHouse ingestion path. Delivery reports are currently derived from operational recipient rows. Introducing ClickHouse would require ingestion, schema evolution, monitoring, reconciliation, backup, and deletion planning—not only a connection string.

## Pending decisions

Identify the expensive reports first. Define acceptable analytics lag, event identity, sorting/partitioning candidates, late-event handling, and exact versus approximate metrics. Compare continuing with PostgreSQL aggregation against operating another store. A large audience alone does not prove ClickHouse is necessary.

Example: receiving the same read callback three times should still produce one logical read observation in the chosen analytics contract, not three successful recipients. A delivered-to-read transition is a new observation, not a duplicate.

## Future verification plan

If selected later, benchmark representative queries and ingestion batches, replay duplicates, inject late transitions, and compare campaign results with PostgreSQL at a shared watermark. No cluster setup or benchmark is performed here. Continue with [database responsibilities](database-responsibilities.md).

# Capacity and boundary testing: future plan

Research date: **19 October 2026**. Group 6 planning document. **No tests in this document were executed for this documentation work. Seven-million-contact support remains unverified.**

## Establish the workload and budgets first

Use [large-audience requirements](large-audience-requirements.md) to agree thresholds for response latency, memory, preparation time, storage, reporting, pause/cancel, and restart recovery. Specify whether the target is raw contact rows or unique eligible recipients.

Use an isolated environment with synthetic data, realistic duplicate/opt-out distributions, and provider calls stubbed or blocked. Include multiple owners, skewed campaign sizes, and multiple sender IDs once supported. The existing deployment-wide single connection must be accounted for rather than assuming multi-number operation already works.

## Planned test matrix

| Area | Planned scenarios and evidence |
| --- | --- |
| Parameter boundaries | Selected-ID and all-contact opt-out paths with total arguments at 32,766, 32,767, and 32,768 for the asyncpg baseline; include owner/WABA bindings. |
| Insert boundaries | Count bindings across all per-row fields and batch metadata; verify oversized input is handled deliberately. |
| Request limits | Explicit-ID cap, oversized body, compact selection reference, prompt preparation acknowledgment. |
| Preparation | Increase dataset sizes up to seven million; capture time, memory, progress, deduplication, and database load. |
| Recovery | Stop before/after batch commit; restart safely without skipped or duplicate recipients. |
| Consent and scope | Opt-outs before/during preparation and sending; cross-owner IDs and references. |
| Sending | Stub latency, throttles, unknown outcomes, concurrency, pause/cancel, and sender ownership. |
| Reporting | Counts, deep pagination, slow exports, late callbacks, and optional ingestion lag/replay. |
| Mixed workload | Preparation, sending, callbacks, ordinary API use, and exports together. |

The driver-boundary source is [asyncpg 0.31.0](https://github.com/MagicStack/asyncpg/blob/v0.31.0/asyncpg/protocol/prepared_stmt.pyx#L129-L132); PostgreSQL's [server limits](https://www.postgresql.org/docs/16/limits.html) differ. Reconfirm deployed versions before implementing assertions. These cases extend earlier [README findings](README.md#findings-verified-on-2026-10-19), which did not measure memory exhaustion or seven-million-contact performance.

## Record capacity evidence

For each run capture commit SHA, hardware/container limits, database and driver versions, indexes, pool sizes, worker counts, batch sizes, stub behavior, contact/recipient counts, distributions, and elapsed time. Record process/container memory, CPU, disk/WAL growth, connection/lock waits, and latency percentiles. PostgreSQL's [EXPLAIN guide](https://www.postgresql.org/docs/16/using-explain.html) informs query evidence; remember actual-plan collection executes queries.

Distinguish synthetic provider throughput from real account/provider capacity. A stub accepting millions of requests does not prove WhatsApp will accept or deliver them at that rate. Keep failures and bottlenecks in the report, and claim support only for the measured configuration and agreed acceptance criteria.

## Pending decisions

Choose the isolated test environment, datasets, acceptance budgets, run duration, resource monitoring, and implementation prerequisites. No environment is provisioned and no provider messages are sent by this guide.

# Large-audience requirements and current bottlenecks

Research date: **19 October 2026**. Group 6 study guide. **Seven million contacts is a target, not measured supported capacity.** No load test is performed here.

## Separate preparation, sending, and reporting

Preparing seven million destinations, issuing seven million provider requests, and reporting their outcomes are separate workloads. A fast preparation API does not establish fast delivery. Provider throughput, recipient/account limits, template eligibility, failures, and consent determine actual sending progress.

Do not turn seven million contacts into a promised delivery deadline without confirming the active number/account's capabilities. Meta's [messaging-limits reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/messaging-limits) was not accessible during this research. Exact current limits and their scope require confirmation before implementation.

## Existing evidence

The [README findings](README.md#findings-verified-on-2026-10-19) record earlier code inspection and local boundary calculations. The current [controller](../../api/modules/broadcasts/controller.py) loads all selected contacts, deduplicates phones in memory, checks all candidate phones through one opt-out query, constructs all recipient objects, and commits before returning.

`audience="all"` avoids transmitting every contact ID but does not remove the all-contact load or opt-out parameter expansion. The sender's chunks of 50 bound later work; they do not bound API-side preparation.

A compact array of IDs 1 through 7,000,000 alone is approximately 52.35 MiB. This is serialized input size, not a measurement of Python memory usage. The driver boundary can fail a request independently of memory exhaustion. Neither proves the whole server crashes.

## Proposed requirements worksheet

| Budget | Evidence to collect; numeric acceptance threshold pending |
| --- | --- |
| API responsiveness | Creation acknowledgment and ordinary API p50/p95/p99 during preparation. |
| Memory | Peak process/container memory by API, preparer, sender, and exporter. |
| Preparation | Time to first batch and full preparation; progress and recovery behavior. |
| Database | Disk/WAL/index growth, I/O, locks, connections, and query latency. |
| Sending | Sustained accepted requests and outcomes under separately confirmed provider limits. |
| Reporting | Count freshness, detail-page latency, export completion and memory. |
| Operations | Pause/cancel responsiveness, restart recovery, and backlog clearance. |

Define whether seven million means imported contacts, selected contact rows, unique normalized numbers, or eligible recipients after suppression. They are not interchangeable totals.

## Research and next decisions

PostgreSQL [limits](https://www.postgresql.org/docs/16/limits.html) and [bulk population guidance](https://www.postgresql.org/docs/16/populate.html) inform possible database approaches. They do not certify OpenPing's capacity. Agree hardware, workload distribution, budgets, and failure scenarios before measuring. Read [selection and snapshots](audience-selection-and-snapshots.md), then [preparation](audience-preparation.md).

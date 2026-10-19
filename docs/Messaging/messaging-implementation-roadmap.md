# Messaging study and implementation roadmap

Research date: **19 October 2026**. Cross-group planning document. This roadmap prepares future work; no implementation, technology selection, deployment, or application tests are completed by creating it.

## How to use the collection

Read the [system overview](messaging-system-overview.md), then each group's links in the [README](README.md). In each topic distinguish provider/database behavior, current OpenPing behavior, proposed options, pending decisions, and future verification. Existing webhook test results remain historical evidence; new test plans are not executed results.

When an implementation starts later, recheck the relevant source version and current code. Record the decision, its reasoning, and its acceptance criteria before turning the guide into code. Documentation prepared, documentation reviewed, design accepted, change implemented, and verification passed are separate milestones.

## Coverage of the six checklist groups

| Group | Documentation prepares you to address | Decision gate before implementation |
| --- | --- | --- |
| 1. Webhooks | Verification, subscriptions, events, listeners, DLR, reliability, production setup. | Confirm hostname/server and deployment configuration for production cutover. Existing guides are preserved. |
| 2. Lifecycle | Outgoing/incoming handling, attempt tracking, failure classification, safe retries, duplicate handling, final reports. | Agree message/attempt states, transition rules, unknown-outcome handling, consent ordering, and metric definitions. |
| 3. Databases | PostgreSQL and ClickHouse concepts, responsibility split, both schema candidates, ingestion, retention. | Agree authority, identities, migration strategy, analytics need/freshness, and deletion/replay contracts. |
| 4. Queues | Redis, RabbitMQ, Kafka, PostgreSQL baseline, comparison, and worker boundaries. | Compare measured workload requirements; select a technology/topology only if justified. |
| 5. Sender coordination | Number identity, same-number exclusion, different-number progress, queues/locks, crashes, ordering, concurrency verification. | Agree persisted sender identity, ownership and handoff guarantees, fairness, and treatment of outstanding requests. |
| 6. Large audiences | Scale budgets, compact APIs, snapshots, background batches, query/memory bounds, consent/deduplication, recovery, indexes, reporting, boundary/load plans. | Agree membership/personalization snapshots, preparation completion contract, numeric capacity budgets, and an isolated verification environment. |

## Suggested dependency order for future work

1. **Agree lifecycle and reporting contracts.** These define what the database, sender, and UI must represent. Use [lifecycle](message-lifecycle.md), [attempts](send-attempts-and-retries.md), [idempotency](messaging-idempotency.md), and [reporting](campaign-reporting.md).
2. **Design operational identities and migrations.** Include sender snapshots, logical messages, attempts, event identities, and uniqueness. Use [schema candidates](messaging-database-design.md). Preserve compatibility with existing campaigns and late callbacks.
3. **Resolve sender coordination as a priority.** The same-number exclusion requirement can be addressed without waiting for ClickHouse or a new broker. Review [scheduling](sender-scheduling.md), [ownership](distributed-broadcast-locking.md), and [fairness](campaign-ordering-and-fairness.md).
4. **Design the scalable audience path.** Set [selection/snapshot rules](audience-selection-and-snapshots.md), [deduplication/consent](audience-deduplication-and-consent.md), and [bounded preparation](audience-preparation.md). Decide when the sender may consider preparation complete.
5. **Choose process and queue topology from evidence.** Use [queue criteria](queue-options-and-tradeoffs.md) and [worker architecture](messaging-worker-architecture.md). Retaining PostgreSQL remains an option.
6. **Plan analytical storage only when the workload justifies it.** Use [responsibilities](database-responsibilities.md), [ClickHouse study](clickhouse-for-messaging.md), [ingestion](analytics-ingestion.md), and [retention](messaging-data-retention.md). Keep send eligibility operationally authoritative.
7. **Implement bounded reporting and measure the result later.** Follow [database performance](large-campaign-database-performance.md), [exports](large-campaign-reporting-and-exports.md), [sender concurrency](sender-concurrency-testing.md), and [capacity verification](messaging-capacity-testing.md). Record outcomes before claiming capacity.

This is a proposed sequence, not a finalized technology decision or permission to begin implementation in the current documentation task. Production HTTPS cutover has its own [prepared deployment instructions](../../deployment/README.md) and external prerequisites.

## Decision record template

For each unresolved topic record: problem and invariant; current evidence; considered options; chosen approach and rationale; identity/ownership rules; failure and recovery behavior; migration/rollback; acceptance criteria; owner and review date. Until reviewed, label the choice **pending**. Do not substitute a preference for measured capacity evidence.

## Research provenance

Official Meta-owned references inform provider behavior; official PostgreSQL, ClickHouse, Redis, RabbitMQ, Kafka, SQLAlchemy, FastAPI, BullMQ, and Debezium documentation inform their respective mechanisms. Links appear next to the relevant discussion in each guide. Repository links identify observations about OpenPing. Direct Meta developer pages returning HTTP 429 and version-specific unknowns are disclosed rather than treated as freshly verified contracts.

Primary entry points are Meta's [official send example](https://www.postman.com/meta/whatsapp-business-platform/request/lwtlz1k/send-message-template-interactive), PostgreSQL's [transaction documentation](https://www.postgresql.org/docs/16/tutorial-transactions.html), and the [Debezium outbox reference](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html). The sequencing and decision gates in this roadmap are OpenPing planning proposals, not instructions prescribed by those sources.

The [README documentation index](README.md#documentation-status-and-reading-order) lists the prepared files. Keep its original implementation checkboxes open until their actual requirements, decisions, or executed verification have been satisfied.

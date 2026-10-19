# Campaign ordering and fairness

Research date: **19 October 2026**. Group 5 design study. Scheduling policies below are options, not changes to the current worker.

## Ordering has several meanings

Campaign order, recipient claim order, HTTP request start order, and delivery order are different. OpenPing can choose which campaign starts first without being able to promise that every recipient receives messages in request order. Concurrency and provider behavior must be considered separately.

The polling worker at the time (since replaced by [RabbitMQ](queue-decision.md)) ordered due campaigns by `run_after` and ran the selected campaign to the end of its current pass. There is no persisted per-number waiting policy. An explicit ID tie-breaker is needed for a deterministic order when schedules match.

## Policies to compare

| Policy | Benefit | Cost or unresolved question |
| --- | --- | --- |
| FIFO among eligible campaigns per sender | Predictable and simple to explain. | A large campaign can delay all later campaigns. |
| Priority then FIFO | Supports urgent operational traffic. | Requires authorization and anti-starvation rules. |
| Campaign runs to completion | Few handoffs and clear ownership. | Pause/backoff and very large campaigns can block the number. |
| Bounded time/recipient slices | Gives waiting campaigns opportunities. | More ownership handoffs; changes the meaning of campaign ordering. |

The requirement prohibits simultaneous campaigns for one sender. It does not itself decide whether a paused campaign retains its position or whether campaigns may alternate non-overlapping slices. Agree that product behavior before choosing queue machinery.

## Eligibility and exceptions

A scheduled campaign should not block an earlier due campaign merely because it was created first. Define preparation readiness, disabled templates, insufficient credentials, manual pause, and cancellation. If rate-limit backoff releases a sender, distinguish a recipient-specific limit from a number/account-wide limit; starting another campaign may hit the same cap.

Different numbers should be independently eligible. Sharding many senders onto one serialized worker can create head-of-line blocking across otherwise independent numbers. Fairness across tenants may need an additional admission or resource-budget policy.

## Research basis

PostgreSQL's [SELECT documentation](https://www.postgresql.org/docs/16/sql-select.html) explains ordering and row-lock behavior, including `SKIP LOCKED`. Skipping locked rows can help workers make progress but does not establish strict FIFO fairness. RabbitMQ's [queue ordering guide](https://www.rabbitmq.com/docs/queues) similarly distinguishes enqueue order from effects of redelivery and competing consumers. The policies above are OpenPing design alternatives inferred from these mechanics.

## Pending decisions and future checks

Specify the ordering key, tie-breaker, priorities, starvation limit, pause/resume position, cancellation removal, backoff treatment, and sender handoff boundary. Later verify deterministic equal-time ordering, long/short campaign fairness, and that a blocked sender cannot unnecessarily block another sender. No scheduler behavior is modified here.

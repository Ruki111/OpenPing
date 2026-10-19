# Sender concurrency: future verification plan

Research date: **19 October 2026**. Group 5 planning document. **None of the checks in this file have been executed as part of the documentation work.** This is not an implementation or capacity claim.

## What evidence must prove

The primary invariant is that at most one campaign issues sends for one `phone_number_id` at a time across independent worker processes. A separate requirement allows different numbers to progress independently. A test that only observes one process or counts database rows cannot establish both properties.

Read [sender scheduling](sender-scheduling.md) and [ownership/recovery](distributed-broadcast-locking.md) before turning this plan into tests.

## Proposed isolated harness

Use an isolated PostgreSQL database and the selected broker, if any. Start at least two independent workers with real coordination and a provider stub. The stub records campaign ID, sender ID, attempt ID, request-start/end times, and allows requests to block on explicit barriers. Prevent accidental calls to live provider endpoints.

Synchronize workers at the actual claim/send boundary instead of relying on arbitrary sleeps. Record ownership tokens/generations and durable attempt states. Analyze overlapping request intervals per sender, with an agreed treatment of in-flight requests during handoff. Database claims and provider-start observations are separate evidence.

## Planned scenario matrix

| Scenario | Expected evidence under the eventual design |
| --- | --- |
| Two campaigns, same number, simultaneous start | One active campaign; the other waits; no cross-campaign send overlap. |
| Two campaigns, different numbers | Both can progress under configured resource budgets. |
| Multiple workers claim one campaign | No duplicate logical send; losing claims are harmless. |
| Worker dies before a request | Recovery follows committed attempt/claim state without losing work silently. |
| Worker dies after provider acceptance | Unknown outcome is retained; normal recovery does not blindly resend. |
| Worker is suspended beyond lease expiry | Replacement and resumed old worker follow the chosen exclusion/drain policy. |
| Stale worker renews, releases, or finishes | Token/generation mismatch prevents corrupting new ownership. |
| Pause/cancel while requests are active | No new sends beyond the documented boundary; active requests are accounted for. |
| Backoff and queued campaigns | Ordering and sender release match the agreed fairness policy. |
| Manual/test send during a broadcast | Behavior matches its explicitly selected participation policy. |

## Research and interpretation

PostgreSQL's [locking documentation](https://www.postgresql.org/docs/16/explicit-locking.html) is the reference for the chosen database lock lifetime; Redis's [lock guide](https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/) applies if Redis is selected. Tests must exercise the actual selected mechanism, not an in-memory substitute.

Capture process counts, timing assumptions, configuration, provider traces, database state, and failures. Report measured behavior and unresolved races honestly. Existing [webhook reliability results](webhook-reliability.md) address a different boundary and do not prove sender-wide serialization.

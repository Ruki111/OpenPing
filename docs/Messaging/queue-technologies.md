# Queue concepts for messaging

Research date: **19 October 2026**. Group 4 study guide. No broker or queue library is selected or installed.

## Jobs and events solve different problems

A job requests work, such as preparing a campaign audience. An event records a fact, such as a message becoming delivered. A job queue usually needs claiming, completion, retry, and scheduling. An event stream often needs retention, independent consumers, and replay. One system may offer both styles, but their semantics still differ.

| Term | Meaning for OpenPing |
| --- | --- |
| Producer | Creates a durable work request or event reference. |
| Worker/consumer | Claims and processes work. |
| Acknowledgment | Says a consumer completed its defined handling boundary. |
| Publisher confirmation | Says the broker accepted a publication under its documented guarantees. |
| Redelivery | Another handling attempt; requires idempotent application effects. |
| Backoff/delay | Defers the next eligible attempt. |
| Concurrency | How many operations execute at once. |
| Rate limit | How much work may start over a time interval. |
| Dead-letter handling | Isolates work that cannot be processed normally. |

A worker acknowledgment is not a WhatsApp delivery receipt. Even durable broker acceptance does not mean a phone received a message. Keep [message lifecycle](message-lifecycle.md) separate from job state.

## Current baseline

At the time of this research OpenPing had a PostgreSQL polling worker (since replaced by [RabbitMQ](queue-decision.md)). It polls due campaigns, conditionally claims them, and invokes a [bounded sender](../../api/modules/broadcasts/sender.py). Delayed execution uses `run_after`; abandoned broadcasts become claimable after a lease. This is a queue architecture even without a separate broker.

## Study paths and official sources

- [Redis queues](redis-queues.md): distinguish Redis primitives from a job library. Start with [XREADGROUP](https://redis.io/docs/latest/commands/xreadgroup/).
- [RabbitMQ](rabbitmq-for-messaging.md): study broker acknowledgments and routing using its [confirmation guide](https://www.rabbitmq.com/docs/confirms).
- [Kafka](kafka-for-messaging.md): study partitioned logs and offsets using the [design documentation](https://kafka.apache.org/41/design/design/).

## Questions before choosing

Identify whether the bottleneck is scheduling latency, audience preparation, database load, provider limits, or analytical replay. Choose a job size—campaign, bounded batch, or individual message—based on memory, recovery, and overhead. A queue payload should usually carry durable IDs and versions rather than millions of contacts or credentials.

Plan for backpressure: if consumers fall behind, the producer needs a bounded admission policy and visible backlog. Seven million recipients do not necessarily require seven million independent broker messages.

Later verify redelivery, bounded in-flight work, poison jobs, delayed work, and crash recovery. Queue performance claims and technology selection remain pending; use the [comparison worksheet](queue-options-and-tradeoffs.md).

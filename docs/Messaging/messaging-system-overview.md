# OpenPing messaging system overview

Research date: **19 October 2026**. Cross-group study guide. Code baseline: `5ec04f6` on `fix-openping`, before this documentation series. Later guide commits change documentation only.

## Current flow

OpenPing represents a broadcast locally as one campaign plus recipient records. The API prepares those records, RabbitMQ consumers (one queue per sending number) send individual requests, and webhooks update delivery evidence. The send response and callback can arrive in either order relative to local persistence.

```mermaid
flowchart TD
    UI[Campaign request] --> API[API validates template and selection]
    API --> PREP[API loads contacts and prepares all recipients]
    PREP --> PG[(PostgreSQL campaign and recipients)]
    PG --> WORK[Polling worker selects a due campaign]
    WORK --> CLAIM[Claim campaign and bounded recipient chunk]
    CLAIM --> META[WhatsApp message request]
    META --> RESULT[Persist accepted, rejected, or unknown outcome]
    RESULT --> PG
    META -. asynchronous callbacks .-> HOOK[Authenticated webhook receiver]
    HOOK --> RECEIPT[Reduce and reconcile delivery receipt]
    RECEIPT --> PG
    HOOK --> CONSENT[Handle recognized consent replies]
    CONSENT --> PG
    PG --> REPORT[Campaign counts, detail pages, and CSV exports]
```

This diagram describes the existing broad structure. It does not show a broker, ClickHouse, generalized inbox, or background audience preparer because those are not current messaging components.

## Code map for studying

| Component | Read this code | Main responsibility |
| --- | --- | --- |
| Request schemas | [schemas.py](../../api/modules/broadcasts/schemas.py) | Selection input, variables, and scheduling validation. |
| Campaign API | [controller.py](../../api/modules/broadcasts/controller.py) | Creation, ownership, counts, exports, pause/cancel/resume. |
| Durable operational data | [model.py](../../api/modules/broadcasts/model.py) | Broadcasts, recipients, latest receipts, and opt-outs. |
| Queue and scheduler | [consumer.py](../../api/modules/broadcasts/consumer.py), [queue.py](../../api/modules/broadcasts/queue.py) | Publish due or abandoned campaigns to RabbitMQ and consume one queue per number. |
| Sending | [sender.py](../../api/modules/broadcasts/sender.py) | Claims, chunks, consent rechecks, provider outcomes, backoff. |
| Provider integration | [client.py](../../api/modules/whatsapp/client.py) | Authenticated Graph requests and endpoint selection. |
| Callbacks | [webhook controller](../../api/modules/webhooks/controller.py) | Verification, signatures, delivery/template events, consent keywords. |
| Reconciliation | [delivery.py](../../api/modules/broadcasts/delivery.py) | Coordinate sender and callback status updates. |
| Database startup | [session.py](../../api/modules/db/session.py) | Engine/session setup and additive schema initialization. |

## Identities that must stay distinct

The local owner scopes contact/campaign access. The WABA identifies a business-account context. The `phone_number_id` identifies the sending/receiving number. A campaign groups logical recipients; a future attempt ID would identify one request. The provider message ID correlates send results and callbacks.

The deployment currently stores one [WhatsApp connection](../../api/modules/whatsapp/model.py). Multi-number routing and sender identity snapshots therefore require explicit future design. A WABA snapshot alone is not enough to select an immutable sending number.

## Existing behavior and open work

Recipients are prepared synchronously and sent in bounded chunks afterward. Receipt reconciliation handles duplicates and reordered status evidence under OpenPing's priority policy. Worker completion is separate from delivery confirmation. Unknown send outcomes are preserved rather than automatically resent during normal resume.

Open work includes a full attempt journal, general incoming-message storage, sender-wide ownership, scalable preparation, bounded exports, and optionally analytical ingestion. Queue and ClickHouse adoption remain decisions, not prerequisites already established by research.

## Primary references and research limits

Meta's official [template-send example](https://www.postman.com/meta/whatsapp-business-platform/request/lwtlz1k/send-message-template-interactive) supports the provider-ID/send contract; [Business Messaging Policy](https://business.whatsapp.com/policy) is the consent reference. Direct developer pages were rate-limited in this session; see the individual guides for the affected references and details to reconfirm.

Study PostgreSQL [transactions](https://www.postgresql.org/docs/16/tutorial-transactions.html) for local state changes. A database transaction does not encompass an external send. The architecture diagram and gap assessment above are based on repository inspection; future architecture options are developed in the [roadmap](messaging-implementation-roadmap.md).

# Campaign reporting definitions

Research date: **19 October 2026**. Group 2 study guide. Proposed metrics require agreement before UI or database changes.

## Report evidence rather than worker completion

The campaign answers how work progressed; recipient state answers what is known about delivery. Report both. A campaign marked `COMPLETED` can still contain `SENT` recipients awaiting callbacks and `IN_FLIGHT` recipients with uncertain outcomes.

The current [controller](../../api/modules/broadcasts/controller.py) groups recipients by status for counts. Its `delivery_outcome` prioritizes pending work, unknown outcomes, failures, and awaiting-delivery states separately from broadcast status. [Delivery reconciliation](../../api/modules/broadcasts/delivery.py) can update recipients after the worker finishes.

## Proposed reporting contract

Use mutually exclusive current-state buckets for accounting, and separately labeled cumulative metrics for funnel reporting:

| Display concept | Candidate definition |
| --- | --- |
| Prepared recipients | Number of materialized recipient records; not necessarily original selected contacts. |
| Queued | `PENDING` recipients waiting to be attempted. |
| Active or outcome unknown | `IN_FLIGHT`; split these meanings if the lifecycle is extended. |
| Accepted, awaiting delivery | Current `SENT` recipients. |
| Delivered, not read | Current `DELIVERED` recipients. |
| Read | Current `READ` recipients. |
| Failed | Current `FAILED` recipients, with failure stage/reason available. |
| Skipped | Current `SKIPPED` recipients, including consent suppression. |

With an exhaustive state set, prepared recipients equal the sum of these exclusive buckets. An illustrative cumulative delivered metric is `DELIVERED + READ`; never add it back into that exclusive sum. A historical "ever accepted" metric needs attempt/event evidence: a recipient currently marked failed might previously have been accepted.

Example: 100 recipients comprise 5 pending, 2 unknown, 10 sent, 20 delivered, 60 read, 2 failed, and 1 skipped. The exclusive sum is 100; delivery confirmed is 80. The campaign still has unresolved work or evidence.

## Pending product decisions

Define whether total means selected contacts, unique normalized destinations, prepared eligible recipients, or attempted messages. Preserve separate preparation exclusion counts so deduplication and opt-outs do not look like lost records. Define failure-rate denominators and whether a retried logical message counts once or by attempt.

Label event time and processing time separately. The current `updated_at` is not a complete set of provider sent/delivered/read timestamps, so do not derive precise delivery latency from it. Unknown and overdue callbacks must not silently become confirmed failures. Define data freshness, export consistency, and how late events revise reports.

## Research and future verification

Read the existing [delivery-report guide](whatsapp-delivery-reports.md) and Meta's [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status), which was rate-limited during this research. Reporting definitions above are OpenPing proposals, not Meta-prescribed metrics.

Later check count reconciliation, zero-recipient campaigns, mixed outcomes, late receipts, retries, and consistency between detail views and exports. Large-campaign count and export strategies are covered in Group 6 documentation when available.

# Campaign-wide deduplication, scope, and consent

Research date: **19 October 2026**. Group 6 study guide. New constraints and consent-history storage are proposed only.

## Current behavior

The [creation controller](../../api/modules/broadcasts/controller.py) filters contacts by owner, converts phone values through `phone_digits`, deduplicates with a Python dictionary, and excludes current WABA opt-outs. The [sender](../../api/modules/broadcasts/sender.py) rechecks opt-outs for each chunk. The [webhook handler](../../api/modules/webhooks/controller.py) handles recognized STOP/START replies.

Digit extraction is the application's current normalization step, not proof of a valid international number, reachability, recipient ownership, or consent. The [recipient model](../../api/modules/broadcasts/model.py) does not enforce campaign/phone uniqueness in the database.

## Deduplicate across the whole campaign

If one phone appears in batch 1 and batch 900, per-batch deduplication still produces two recipients. A candidate database invariant is unique `(campaign_id, canonical_destination)`. Choose canonicalization rules before backfilling or enforcing it. Handle missing country codes and ambiguous/invalid inputs explicitly rather than guessing.

PostgreSQL [uniqueness constraints](https://www.postgresql.org/docs/16/ddl-constraints.html) can enforce the chosen identity under concurrent preparation. [Conflict handling](https://www.postgresql.org/docs/16/sql-insert.html) can make replay safe once the correct constraint exists. A conflict must also have a deterministic personalization policy: which contact's name or variables win when several contacts share a destination?

## Consent is a separate eligibility decision

Meta's [Business Messaging Policy](https://business.whatsapp.com/policy) requires recipient permission and honoring opt-outs. Absence from OpenPing's suppression table is not, by itself, evidence of permission. The current START behavior removes a suppression row; a fuller consent design should explain what evidence is required for re-enrollment.

Membership snapshots do not freeze permission forever. Check eligibility again near the send boundary so an opt-out after preparation is respected. A remaining race exists between the final check and an already-started external request; define that boundary and what the product tells operators.

## Owner and account boundaries

Scope source contacts and campaign access by owner, and sender credentials/opt-outs by the intended business account. Current opt-outs are business-wide within a WABA; decide whether future consent categories or sender-specific policies supplement that scope. Do not replace WABA scope with owner scope accidentally and allow another owner's campaign to bypass a business-wide STOP.

## Pending decisions and future checks

Settle canonical number validation, conflict winner, campaign-wide uniqueness, consent evidence, suppression categories, import provenance, and re-enrollment rules. Later verify duplicates across distant batches, concurrent preparation retries, cross-owner input, new opt-outs during preparation/sending, and contradictory reordered STOP/START events. No contact data or suppression records are changed here.

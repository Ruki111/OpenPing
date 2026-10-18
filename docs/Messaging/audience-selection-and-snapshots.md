# Compact audience selection and snapshot rules

Research date: **19 October 2026**. Group 6 design study. API changes and snapshot semantics remain pending.

## Avoid putting the audience inside the request

The [creation schema](../../api/modules/broadcasts/schemas.py) accepts an unbounded selected-ID list or `audience="all"`. The [controller](../../api/modules/broadcasts/controller.py) then resolves the audience synchronously. A bounded explicit list is still useful for small selections, while large audiences need a compact server-side reference.

| Candidate API input | What must be defined |
| --- | --- |
| Server-side filters | Allowed fields, account scope, normalized filter version, evaluation time. |
| Saved segment ID/revision | Authorization, immutable revision or dynamic behavior, deleted segment handling. |
| Uploaded audience reference | Ownership, validation progress, file limits, expiry, phone/contact matching. |
| Explicit contact IDs | Maximum count/body size, duplicate handling, unknown and foreign-owner IDs. |

An uploaded or saved reference must be scoped to the current owner/account. A guessed reference must not allow someone to select another user's audience.

## Decide when membership freezes

Compare creation-time materialization, scheduled-start materialization, and incremental materialization with explicitly defined consistency. Store the chosen selection expression/revision and its evaluation boundary with the campaign. Snapshot membership and snapshot personalization are different: keeping a contact ID does not freeze its name or variable values.

PostgreSQL's [isolation documentation](https://www.postgresql.org/docs/16/transaction-iso.html) explains why separate Read Committed queries can see different committed data. Keyset pagination with a captured maximum contact ID excludes some later inserts, but does not freeze edits, deletions, or changing filter membership. It is a scan boundary, not a full snapshot guarantee.

Options include materializing IDs/destinations in a controlled database operation, accepting documented batch-time membership, or maintaining versioned source data. A long-running database snapshot has operational cost; assess transaction lifetime and cleanup pressure before selecting it.

## Concrete example

A scheduled campaign targets contacts tagged "customers." A contact is added, another loses the tag, and a third changes phone number before the campaign starts. The design must state which people and which destinations are included. Regardless of the membership choice, a later opt-out still needs a send-time eligibility check.

## Pending decisions and future checks

Define the explicit-ID cap, selection revision, timezone/scheduling behavior, concurrent contact edits, deletion policy, personalization snapshot, rescheduling, and whether preparation may be restarted with the same membership. Validate ownership again when background work loads the reference.

Later test changing segments during multi-batch preparation, deleted contacts, expired uploads, repeated create requests, and equal selection expressions under different owners. No API endpoint or database snapshot is created here. Continue with [bounded preparation](audience-preparation.md).

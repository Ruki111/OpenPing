# PostgreSQL for messaging

Research date: **19 October 2026**. Group 3 study guide. PostgreSQL is already used; schema changes below remain proposals. References use PostgreSQL 16 to match the existing reliability-test baseline, not to assert the production server version.

## Concepts to understand

A transaction groups database writes into an all-or-nothing unit. For example, claiming recipients and recording their attempt intent should not leave only half the intended database changes committed. PostgreSQL's [transaction tutorial](https://www.postgresql.org/docs/16/tutorial-transactions.html) explains commit and rollback. An HTTP request to Meta remains outside that transaction.

Relationships express ownership and identity: campaigns have recipients; recipients refer to contacts; messages have attempts and delivery observations. [Constraints](https://www.postgresql.org/docs/16/ddl-constraints.html) enforce permitted values and uniqueness even when two processes race. A pre-insert application lookup alone does not prevent concurrent duplicates. Nullable keys need explicit thought because null handling affects uniqueness.

[Transaction isolation](https://www.postgresql.org/docs/16/transaction-iso.html) determines which concurrent changes a query can see. Multiple paginated queries under the default Read Committed level do not automatically share one frozen audience. Use explicit snapshot semantics rather than assuming a long preparation job sees a stable contact list.

## Current OpenPing mapping

The [database session setup](../../api/modules/db/session.py) uses SQLAlchemy's async engine and SQLModel sessions. [Broadcast models](../../api/modules/broadcasts/model.py) contain campaigns, recipients, latest delivery receipts, and opt-outs. Initialization uses model creation plus additive SQL; a startup advisory lock serializes schema initialization. That lock does not serialize campaign sending.

The [sender](../../api/modules/broadcasts/sender.py) uses conditional updates and bounded recipient claims. The [delivery reducer](../../api/modules/broadcasts/delivery.py) uses conflict handling to coordinate sender and callback writes. These are concrete examples to read before choosing a new queue or database.

## Indexes should follow access patterns

A candidate `(broadcast_id, status, id)` index could support pending-recipient claims. A sender scheduling index needs the eventual persisted sender key. These are hypotheses, not verified index recommendations. [Multicolumn index documentation](https://www.postgresql.org/docs/16/indexes-multicolumn.html) explains why column order matters. Each additional index also costs writes and storage.

## Pending decisions and future verification

Document transaction boundaries, uniqueness scopes, nullable identity handling, migration/backfill strategy, and the required isolation for preparation. Specify pool capacity across API replicas and workers; more workers can exhaust database connections rather than increase throughput.

Later review query plans with representative distributions, race duplicate insertions, roll back a failed batch, and restart after a claim commit. No database connection, migration, or application test is required to read or complete this guide. Continue with [schema candidates](messaging-database-design.md).

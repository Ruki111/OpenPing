import hashlib
import json
import logging
from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.contacts import PHONE_DIGITS_SQL
from app.core.security import decrypt_secret, encrypt_secret, needs_encrypting
from app.core.settings import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False)

# create_all omits new columns on existing tables; apply idempotent additive migrations here.
_COLUMN_ADDITIONS = (
    # Webhooks aren't recorded any more.
    "DROP TABLE IF EXISTS webhook_receipts",
    # Broadcasts record their own routes as they send; old history isn't indexed.
    "DROP TABLE IF EXISTS inbox_route_backfill",
    # A conversation's ID is derived from its identity; the alias row only repeated it.
    "DROP TABLE IF EXISTS inbox_identity_aliases",
    # Inbox statuses carry their attempt in the callback data; nothing waits to be matched.
    "DROP TABLE IF EXISTS inbox_pending_statuses",
    # Unfinished work is found from the rows themselves: QUEUED/STAGING intents and PENDING
    # assets. A queued read acknowledgement is dropped with the table.
    "ALTER TABLE inbox_media_assets ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE inbox_media_assets ADD COLUMN IF NOT EXISTS due_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "DROP TABLE IF EXISTS inbox_jobs",
    # A browser that reconnects reloads the latest messages; there is no change log to replay.
    "DROP TABLE IF EXISTS inbox_changes",
    # A reply is sent to Meta once; a rejection is FAILED, with no attempt history or automatic retry.
    "DROP TABLE IF EXISTS inbox_send_attempts",
    # Replies wait in Redis and their states are ClickHouse events; no row per reply in PostgreSQL.
    "DROP TABLE IF EXISTS inbox_send_intents",
    # Send spacing lives in memory with the sender turn's holder.
    "DROP TABLE IF EXISTS inbox_sender_budgets",
    # Meta IDs resolve from inbox_message_keys.wamid (replies) and ClickHouse message_events (broadcasts).
    "DROP TABLE IF EXISTS inbox_provider_routes",
    # Consent lives in opt_outs: a START keeps its row, unsuppressed, with the keyword's time.
    "ALTER TABLE opt_outs ADD COLUMN IF NOT EXISTS suppressed BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE opt_outs ADD COLUMN IF NOT EXISTS keyword_at TIMESTAMPTZ",
    "ALTER TABLE opt_outs ADD COLUMN IF NOT EXISTS marketing_stopped BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE opt_outs ADD COLUMN IF NOT EXISTS marketing_at TIMESTAMPTZ",
    """DO $$ BEGIN IF to_regclass('inbox_consent_clocks') IS NOT NULL THEN
        INSERT INTO opt_outs (waba_id, phone, source, suppressed, keyword_at, created_at)
        SELECT waba_id, phone, 'keyword', FALSE, COALESCE(provider_at, NOW()), NOW() FROM inbox_consent_clocks
        ON CONFLICT (waba_id, phone) DO UPDATE SET keyword_at = EXCLUDED.keyword_at;
        DROP TABLE inbox_consent_clocks;
    END IF; END $$""",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS status VARCHAR NOT NULL DEFAULT 'DRAFT'",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS meta_template_id VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS waba_id VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS rejected_reason VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS quality_score VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS status_updated_at TIMESTAMPTZ",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "CREATE INDEX IF NOT EXISTS ix_templates_status ON templates (status)",
    # Broadcasts send to an upload and track progress on their own row; the
    # send list is gone. See docs/Messaging/upload-based-sending.md.
    "DROP TABLE IF EXISTS broadcast_recipients",
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS closed_out_at",
    # Replaced by status_reason, which the workflow writes with each status.
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS error",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS status_reason VARCHAR",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS pause_code INTEGER",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS upload_id UUID REFERENCES uploads (id)",
    "CREATE INDEX IF NOT EXISTS ix_broadcasts_upload_id ON broadcasts (upload_id)",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS taken_through VARCHAR NOT NULL DEFAULT ''",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS in_flight JSONB NOT NULL DEFAULT '[]'",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS retry JSONB NOT NULL DEFAULT '[]'",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS retry_held_back BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE uploads ADD COLUMN IF NOT EXISTS columns JSONB NOT NULL DEFAULT '[]'",
    "ALTER TABLE uploads ADD COLUMN IF NOT EXISTS batches_done INTEGER[] NOT NULL DEFAULT '{}'",
    "ALTER TABLE uploads ADD COLUMN IF NOT EXISTS rows_total INTEGER",
    # How to read the rows travels in each queued batch; the rest was display only.
    "ALTER TABLE uploads DROP COLUMN IF EXISTS headers",
    "ALTER TABLE uploads DROP COLUMN IF EXISTS column_mapping",
    "ALTER TABLE uploads DROP COLUMN IF EXISTS error",
    "ALTER TABLE uploads DROP COLUMN IF EXISTS invalid_rows",
    "ALTER TABLE uploads DROP COLUMN IF EXISTS new_contacts",
    # An upload's contacts live in Redis now (uploads/audience.py). Uploads
    # whose list was only here can't send any more.
    "UPDATE uploads SET status = 'EXPIRED' WHERE status = 'DONE' AND to_regclass('upload_contacts') IS NOT NULL",
    "DROP TABLE IF EXISTS upload_contacts",
    # Contacts are shared: one per number for every user. owner_id became
    # created_by, and nothing filters on it any more.
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'contacts' AND column_name = 'owner_id') THEN
            ALTER TABLE contacts RENAME COLUMN owner_id TO created_by;
        END IF;
    END $$;
    """,
    "DROP INDEX IF EXISTS ix_contacts_owner_id",
    f"ALTER TABLE contacts ADD COLUMN IF NOT EXISTS phone_digits VARCHAR GENERATED ALWAYS AS ({PHONE_DIGITS_SQL}) STORED",
    # Merge numbers stored more than once, from before the unique index, into
    # the oldest contact, which is kept exactly as it is.
    """
    WITH keep AS (
        SELECT id, first_value(id) OVER (PARTITION BY phone_digits ORDER BY id) AS kept
        FROM contacts WHERE phone_digits <> ''
    )
    DELETE FROM contacts c USING keep WHERE c.id = keep.id AND keep.id <> keep.kept
    """,
    # Partial: a contact with no digits at all isn't a number to dedupe.
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_contacts_phone_digits ON contacts (phone_digits) WHERE phone_digits <> ''",
    "CREATE INDEX IF NOT EXISTS ix_templates_meta_template_id ON templates (meta_template_id)",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS run_after TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "CREATE INDEX IF NOT EXISTS ix_broadcasts_status_run_after ON broadcasts (status, run_after)",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS phone_number_id VARCHAR",
    # Broadcasts run as Temporal workflows: no claims, leases, holds or republishing.
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS lease_generation",
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS published_at",
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS sender_hold",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS on_limit VARCHAR NOT NULL DEFAULT 'wait'",
    "CREATE INDEX IF NOT EXISTS ix_broadcasts_phone_number_id_status ON broadcasts (phone_number_id, status)",
    # Message history moved to ClickHouse only: the outbox that copied it
    # there, and the flag that tracked copying old broadcasts, are gone.
    "DROP TABLE IF EXISTS analytics_outbox",
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS history_backfilled",
    # Duplicate sends: one create request makes one broadcast. A
    # subtransaction for the same reason as uq_templates_meta_template_id below.
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS request_key VARCHAR",
    # Reminder broadcasts are gone. One still running would now go to everyone, repliers included:
    # the next chunk sees CANCELLED and stops. A PAUSED one's workflow only wakes on a signal, so
    # list those before deploying and terminate broadcast-<id> by hand (see docs/broadcast.md).
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'broadcasts' AND column_name = 'reminder_of') THEN
            UPDATE broadcasts SET status = 'CANCELLED', completed_at = NOW()
            WHERE reminder_of IS NOT NULL AND status IN ('QUEUED', 'SENDING', 'WAITING', 'PAUSED');
        END IF;
    END $$;
    """,
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS reminder_of",
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS reminder_template_id",
    "ALTER TABLE broadcasts DROP COLUMN IF EXISTS reminder_variables",
    "DROP INDEX IF EXISTS ix_inbox_conversation_phone",
    """
    DO $$
    BEGIN
        CREATE UNIQUE INDEX IF NOT EXISTS uq_broadcasts_owner_request_key
            ON broadcasts (owner_id, request_key);
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'broadcasts.request_key is not unique, index skipped: %', SQLERRM;
    END $$;
    """,
    # No roles: every user is the workspace admin. Dropping the column drops its foreign key.
    "ALTER TABLE users DROP COLUMN IF EXISTS role_id",
    "DROP TABLE IF EXISTS roles",
    # AWS credentials were never used. Dropping the column drops its foreign key.
    "ALTER TABLE users DROP COLUMN IF EXISTS aws_credentials_id",
    "DROP TABLE IF EXISTS aws_credentials",
    # Delivery statuses live only in ClickHouse now.
    "DROP TABLE IF EXISTS delivery_receipts",
    # A self-hosted install verifies neither email nor phone.
    "ALTER TABLE users DROP COLUMN IF EXISTS email_verified",
    "ALTER TABLE users DROP COLUMN IF EXISTS phone_verified",
    "ALTER TABLE users DROP COLUMN IF EXISTS pending_email",
    # Settings shows when the account was created and the business time zone.
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS timezone VARCHAR",
    # An existing account's join date is the time inside its UUIDv7 ID (the first 48 bits, in ms).
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_name = 'users' AND column_name = 'created_at') THEN
            ALTER TABLE users ADD COLUMN created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
            UPDATE users SET created_at = to_timestamp(
                ('x' || substr(replace(id::text, '-', ''), 1, 12))::bit(48)::bigint / 1000.0);
        END IF;
    END $$;
    """,
    # Tokens from before scopes keep what tokens can still do. The list is frozen: later scopes aren't theirs.
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_name = 'api_tokens' AND column_name = 'scopes') THEN
            ALTER TABLE api_tokens ADD COLUMN scopes JSONB NOT NULL DEFAULT '[]';
            UPDATE api_tokens SET scopes = '["contacts:read", "contacts:write", "templates:read", "broadcasts:read",
                                             "broadcasts:write", "inbox:read", "inbox:write"]';
        END IF;
    END $$;
    """,
    # Templates imported from Meta have no local creator, and visibility is
    # scoped by waba_id rather than by owner. Naturally idempotent.
    "ALTER TABLE templates ALTER COLUMN owner_id DROP NOT NULL",
    # A unique Meta ID makes concurrent syncs idempotent; NULL drafts are unaffected. Use a
    # subtransaction so existing duplicates cannot abort startup's entire transaction.
    """
    DO $$
    BEGIN
        CREATE UNIQUE INDEX IF NOT EXISTS uq_templates_meta_template_id
            ON templates (meta_template_id);
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'templates.meta_template_id is not unique, index skipped: %', SQLERRM;
    END $$;
    """,
    # Repair databases that picked up the naive TIMESTAMP these columns were
    # first shipped with; the API only ever writes aware UTC.
    """
    DO $$
    DECLARE column_name_to_fix text;
    BEGIN
        FOREACH column_name_to_fix IN ARRAY
            ARRAY['status_updated_at', 'created_at', 'updated_at']
        LOOP
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'templates'
                  AND column_name = column_name_to_fix
                  AND data_type = 'timestamp without time zone'
            ) THEN
                EXECUTE format(
                    'ALTER TABLE templates ALTER COLUMN %I TYPE TIMESTAMPTZ '
                    'USING %I AT TIME ZONE ''UTC''',
                    column_name_to_fix, column_name_to_fix
                );
            END IF;
        END LOOP;
    END $$;
    """,
)


def load_models() -> None:
    """Register every table with SQLModel.metadata. Needed before create_all, and in any process
    that inserts rows, so foreign keys to tables it never imports (users) resolve."""
    from app.models import api_tokens as api_tokens_model  # noqa: F401
    from app.models import broadcasts as broadcasts_model  # noqa: F401
    from app.models import contacts as contacts_model  # noqa: F401
    from app.models import flows as flow_workflow_model  # noqa: F401
    from app.models import sessions as sessions_model  # noqa: F401
    from app.models import templates as templates_model  # noqa: F401
    from app.models import uploads as uploads_model  # noqa: F401
    from app.models import users as model  # noqa: F401
    from app.models import whatsapp as whatsapp_model  # noqa: F401

    from app.models import inbox as inbox_model  # noqa: F401


async def _encrypt_stored_credentials(conn) -> None:
    """Encrypts rows saved as plain text or with an earlier key. Reading every row stops a wrong
    key here, at startup, instead of on the first send."""
    if settings.credentials_key_is_public:
        logger.warning("CREDENTIALS_ENCRYPTION_KEY is not set or is the public default, so it does not protect "
                       "stored WhatsApp credentials. Set your own; stored credentials move to it at the next start.")
    # Locked, so a token saved meanwhile isn't overwritten with the one read here.
    rows = (await conn.execute(text("SELECT id, access_token, app_secret FROM whatsapp_connections FOR UPDATE"))).all()
    for row_id, *stored in rows:
        plain = [decrypt_secret(value) for value in stored]
        if any(map(needs_encrypting, stored)):
            token, secret = map(encrypt_secret, plain)
            await conn.execute(text("UPDATE whatsapp_connections SET access_token = :token, app_secret = :secret WHERE id = :id"),
                               {"token": token, "secret": secret, "id": row_id})


async def init_db() -> None:
    load_models()
    async with engine.begin() as conn:
        # Serialize create_all across processes; its existence check races.
        await conn.execute(text("SELECT pg_advisory_xact_lock(711946205)"))
        # IDs became UUIDs with no migration: a database from before can't be upgraded in place.
        if await conn.scalar(text("SELECT data_type FROM information_schema.columns "
                                  "WHERE table_name = 'users' AND column_name = 'id'")) == "integer":
            raise RuntimeError("This database has integer IDs; IDs are UUIDs now. Recreate it (and ClickHouse's tables).")
        await conn.run_sync(SQLModel.metadata.create_all)
        for statement in _COLUMN_ADDITIONS:
            await conn.execute(text(statement))
        await _encrypt_stored_credentials(conn)


async def lock(session: AsyncSession, *parts) -> None:
    # Transaction-scoped cross-process lock. Fixed digest, never Python hash().
    key = int.from_bytes(hashlib.sha256(json.dumps(parts).encode()).digest()[:8], "big", signed=True)
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSession(engine) as session:
        yield session

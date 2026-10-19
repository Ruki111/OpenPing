from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings

engine = create_async_engine(settings.database_url, echo=False)

# create_all only creates missing tables, never missing columns, so columns
# added to an existing model need a nudge. Kept idempotent and additive —
# swap this for Alembic once migrations need to do more than ADD COLUMN.
_COLUMN_ADDITIONS = (
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS status VARCHAR NOT NULL DEFAULT 'DRAFT'",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS meta_template_id VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS waba_id VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS rejected_reason VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS quality_score VARCHAR",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS status_updated_at TIMESTAMPTZ",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "ALTER TABLE templates ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "CREATE INDEX IF NOT EXISTS ix_templates_status ON templates (status)",
    # Every contacts query filters on owner_id.
    "CREATE INDEX IF NOT EXISTS ix_contacts_owner_id ON contacts (owner_id)",
    "CREATE INDEX IF NOT EXISTS ix_templates_meta_template_id ON templates (meta_template_id)",
    # Every delivery-status webhook looks a recipient up by wamid, and the
    # broadcast detail page reads one broadcast's recipients in id order.
    "CREATE INDEX IF NOT EXISTS ix_broadcast_recipients_message_id ON broadcast_recipients (message_id)",
    "CREATE INDEX IF NOT EXISTS ix_broadcast_recipients_broadcast_id ON broadcast_recipients (broadcast_id)",
    # The worker polls for due broadcasts by these two.
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS run_after TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "CREATE INDEX IF NOT EXISTS ix_broadcasts_status_run_after ON broadcasts (status, run_after)",
    # Per-number sending: the claim checks for another SENDING broadcast on
    # the same number, and the scheduler tracks what RabbitMQ already holds.
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS phone_number_id VARCHAR",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS sender_hold BOOLEAN NOT NULL DEFAULT FALSE",
    "CREATE INDEX IF NOT EXISTS ix_broadcasts_phone_number_id_status ON broadcasts (phone_number_id, status)",
    # Existing broadcasts get FALSE: they predate the outbox and are backfilled
    # into ClickHouse once. The model writes TRUE for new ones.
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS history_backfilled BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS closed_out_at TIMESTAMPTZ",
    # Duplicate sends: one create request makes one broadcast, and one
    # broadcast messages a number once. Subtransactions for the same reason
    # as uq_templates_meta_template_id below.
    "ALTER TABLE broadcasts ADD COLUMN IF NOT EXISTS request_key VARCHAR",
    """
    DO $$
    BEGIN
        CREATE UNIQUE INDEX IF NOT EXISTS uq_broadcasts_owner_request_key
            ON broadcasts (owner_id, request_key);
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'broadcasts.request_key is not unique, index skipped: %', SQLERRM;
    END $$;
    """,
    """
    DO $$
    BEGIN
        CREATE UNIQUE INDEX IF NOT EXISTS uq_broadcast_recipients_broadcast_phone
            ON broadcast_recipients (broadcast_id, phone);
    EXCEPTION WHEN OTHERS THEN
        RAISE WARNING 'broadcast_recipients has a number twice in one broadcast, index skipped: %', SQLERRM;
    END $$;
    """,
    # The analytics relay resolves webhook events to recipients by wamid.
    "CREATE INDEX IF NOT EXISTS ix_analytics_outbox_unresolved ON analytics_outbox (message_id) WHERE recipient_id IS NULL",
    # Templates imported from Meta have no local creator, and visibility is
    # scoped by waba_id rather than by owner. Naturally idempotent.
    "ALTER TABLE templates ALTER COLUMN owner_id DROP NOT NULL",
    # Makes import idempotent: two concurrent syncs cannot both insert the same
    # Meta template. Wrapped in a subtransaction because every statement here
    # runs inside one engine.begin() — a bare CREATE UNIQUE INDEX tripping over
    # pre-existing duplicates would abort the whole transaction and the app
    # would fail to boot. NULLs are unlimited in a unique index, so DRAFT rows
    # (no meta_template_id) are unaffected.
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


async def init_db() -> None:
    # Import models so they register with SQLModel.metadata before create_all.
    from modules.analytics import model as analytics_model  # noqa: F401
    from modules.aws_credentials import model as aws_credentials_model  # noqa: F401
    from modules.broadcasts import model as broadcasts_model  # noqa: F401
    from modules.contacts import model as contacts_model  # noqa: F401
    from modules.templates import model as templates_model  # noqa: F401
    from modules.user import model  # noqa: F401
    from modules.user_roles import model as user_roles_model  # noqa: F401
    from modules.whatsapp import model as whatsapp_model  # noqa: F401

    async with engine.begin() as conn:
        # Serialize create_all across processes; its existence check races.
        await conn.execute(text("SELECT pg_advisory_xact_lock(711946205)"))
        await conn.run_sync(SQLModel.metadata.create_all)
        for statement in _COLUMN_ADDITIONS:
            await conn.execute(text(statement))


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSession(engine) as session:
        yield session

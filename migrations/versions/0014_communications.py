"""Persist private conversations, messages and in-app notification references."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

DDL = (
    """
    CREATE TABLE conversations (
        id uuid PRIMARY KEY,
        listing_id uuid NOT NULL REFERENCES listings(id) ON DELETE RESTRICT,
        tenant_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        landlord_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        last_message_at timestamptz,
        UNIQUE (listing_id, tenant_id),
        CHECK (tenant_id <> landlord_id)
    )
    """,
    "CREATE INDEX conversations_tenant_page_idx "
    "ON conversations (tenant_id, created_at DESC, id DESC)",
    "CREATE INDEX conversations_landlord_page_idx "
    "ON conversations (landlord_id, created_at DESC, id DESC)",
    """
    CREATE TABLE conversation_messages (
        id uuid PRIMARY KEY,
        conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE RESTRICT,
        sender_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        client_key uuid NOT NULL,
        body text NOT NULL CHECK (char_length(btrim(body)) BETWEEN 1 AND 4000),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        UNIQUE (conversation_id, sender_id, client_key)
    )
    """,
    """
    CREATE INDEX conversation_messages_page_idx
    ON conversation_messages (conversation_id, created_at DESC, id DESC)
    """,
    """
    CREATE TABLE in_app_notifications (
        id uuid PRIMARY KEY,
        recipient_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        message_id uuid NOT NULL UNIQUE REFERENCES conversation_messages(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )
    """,
    """
    CREATE INDEX in_app_notifications_page_idx
    ON in_app_notifications (recipient_id, created_at DESC, id DESC)
    """,
)


def upgrade() -> None:
    for statement in DDL:
        op.execute(statement)


def downgrade() -> None:
    for table in ("in_app_notifications", "conversation_messages", "conversations"):
        op.execute(f"DROP TABLE {table}")

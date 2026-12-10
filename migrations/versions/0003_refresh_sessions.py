"""Add local authentication persistence.

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

# Inert PHC value for old teaching fixtures, with a zero digest and no known password.
DISABLED_HASH = "$argon2id$v=19$m=32768,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$" + "A" * 43
HASH_PATTERN = r"^\$argon2id\$v=19\$m=[0-9]+,t=[0-9]+,p=[0-9]+\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+$"


def upgrade() -> None:
    op.execute(
        f"UPDATE accounts SET password_hash = '{DISABLED_HASH}' "
        f"WHERE password_hash !~ '{HASH_PATTERN}'"
    )
    op.execute(
        f"ALTER TABLE accounts ADD CONSTRAINT accounts_argon2id_format "
        f"CHECK (password_hash ~ '{HASH_PATTERN}')"
    )
    op.execute(
        "ALTER TABLE accounts ADD CONSTRAINT accounts_status_allowed "
        "CHECK (status IN ('ACTIVE', 'BLOCKED'))"
    )
    op.execute(
        """
        CREATE TABLE refresh_sessions (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            token_digest text NOT NULL UNIQUE CHECK (length(token_digest) = 64),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT refresh_sessions_dates_ordered CHECK (created_at < expires_at)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE refresh_sessions")
    op.execute("ALTER TABLE accounts DROP CONSTRAINT accounts_status_allowed")
    op.execute("ALTER TABLE accounts DROP CONSTRAINT accounts_argon2id_format")
    # Old invalid fixture strings are not restored, since they are not credentials.

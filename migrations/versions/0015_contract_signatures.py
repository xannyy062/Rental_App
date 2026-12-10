"""Store demo code verifier state and immutable signature receipts.

Revision ID: 0015
Revises: 0014
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE signature_codes (
            id uuid PRIMARY KEY,
            contract_version_id uuid NOT NULL REFERENCES contract_versions(id) ON DELETE RESTRICT,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            code_digest bytea NOT NULL CHECK (octet_length(code_digest) = 32),
            attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
            issued_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL CHECK (expires_at > issued_at),
            invalidated_at timestamptz,
            delivered_at timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE INDEX signature_codes_issue_idx
        ON signature_codes (contract_version_id,account_id,issued_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX signature_codes_delivery_idx ON signature_codes(issued_at,id)
        WHERE delivered_at IS NULL AND invalidated_at IS NULL
        """
    )
    op.execute(
        """
        CREATE TABLE contract_signatures (
            id uuid PRIMARY KEY,
            contract_version_id uuid NOT NULL REFERENCES contract_versions(id) ON DELETE RESTRICT,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            signed_at timestamptz NOT NULL,
            content_digest text NOT NULL CHECK (content_digest ~ '^[0-9a-f]{64}$'),
            UNIQUE (contract_version_id, account_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE contract_signatures")
    op.execute("DROP TABLE signature_codes")

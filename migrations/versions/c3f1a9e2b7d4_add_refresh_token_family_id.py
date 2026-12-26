"""add refresh token family_id

Revision ID: c3f1a9e2b7d4
Revises: 7845d89f3148
Create Date: 2026-12-26 17:10:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3f1a9e2b7d4"
down_revision: Union[str, Sequence[str], None] = "7845d89f3148"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add family_id to refresh_tokens, backfilling existing rows."""
    # Existing rows have no family yet: add nullable, give each row its own
    # family (family_id = id), then enforce NOT NULL.
    op.add_column("refresh_tokens", sa.Column("family_id", sa.Uuid(), nullable=True))
    op.execute(sa.text("UPDATE refresh_tokens SET family_id = id"))
    op.alter_column(
        "refresh_tokens",
        "family_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
    op.create_index(
        op.f("ix_refresh_tokens_family_id"),
        "refresh_tokens",
        ["family_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop family_id from refresh_tokens."""
    op.drop_index(op.f("ix_refresh_tokens_family_id"), table_name="refresh_tokens")
    op.drop_column("refresh_tokens", "family_id")

"""Add the stored-title autocomplete index.

Revision ID: 4a8c9d12e607
Revises: 7c91f6a2d804

Handwritten, additive migration. Existing tables, columns and rows are unchanged.
The shared extension is intentionally retained on downgrade.
"""

import sqlalchemy as sa
from alembic import op

revision = "4a8c9d12e607"
down_revision = "7c91f6a2d804"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_index(
        "ix_games_name_lower_trgm",
        "games",
        [sa.text("lower(name) gin_trgm_ops")],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_games_name_lower_trgm", table_name="games")

"""Add personal game bookmarks.

Revision ID: c61f49b72ae3
Revises: 4a8c9d12e607

Handwritten, additive migration. Existing tables, columns and rows are unchanged.
"""

import sqlalchemy as sa
from alembic import op

revision = "c61f49b72ae3"
down_revision = "4a8c9d12e607"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_games",
        sa.Column("steamid64", sa.String(length=255), nullable=False),
        sa.Column("steam_app_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["steamid64"], ["users.steamid64"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["steam_app_id"], ["games.steam_app_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("steamid64", "steam_app_id"),
    )
    op.create_index(
        "ix_saved_games_account_created_app",
        "saved_games",
        ["steamid64", sa.text("created_at DESC"), "steam_app_id"],
    )


def downgrade() -> None:
    op.drop_table("saved_games")

"""Index Phase B full-text retrieval for games meeting the review floor.

Revision ID: d2a83c649fe1
Revises: c61f49b72ae3
"""

import sqlalchemy as sa
from alembic import op

revision = "d2a83c649fe1"
down_revision = "c61f49b72ae3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_games_review_eligible_search_document",
        "games",
        [
            sa.text(
                "((setweight(to_tsvector('english'::regconfig, coalesce(short_description, '')), 'A') "
                "|| setweight(to_tsvector('english'::regconfig, "
                "(coalesce(CAST(genres AS TEXT), '') || ' ' || coalesce(CAST(categories AS TEXT), ''))), 'B')) "
                "|| setweight(to_tsvector('english'::regconfig, name), 'C'))"
            )
        ],
        postgresql_using="gin",
        postgresql_where=sa.text("total_reviews >= 100"),
    )


def downgrade() -> None:
    op.drop_index("ix_games_review_eligible_search_document", table_name="games")

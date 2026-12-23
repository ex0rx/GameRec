from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Index,
    Integer,
    Text,
    func,
    literal_column,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from gamerec.db import Base

# Use PostgreSQL's canonical spelling so Alembic compares the expression correctly.
_SEARCH_NON_TITLE_SQL = (
    "setweight(to_tsvector('english'::regconfig, COALESCE(short_description, ''::text)), 'A'::\"char\")"
    " || setweight(to_tsvector('english'::regconfig, (COALESCE(genres::text, ''::text)"
    " || ' '::text) || COALESCE(categories::text, ''::text)), 'B'::\"char\")"
)
_SEARCH_DOCUMENT_SQL = (
    f"(({_SEARCH_NON_TITLE_SQL})"
    " || setweight(to_tsvector('english'::regconfig, name), 'C'::\"char\"))"
)


def game_search_non_title_document() -> ColumnElement:
    return literal_column(f"({_SEARCH_NON_TITLE_SQL})", type_=TSVECTOR)


def game_search_document() -> ColumnElement:
    return literal_column(_SEARCH_DOCUMENT_SQL, type_=TSVECTOR)


class Game(Base):
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)

    steam_app_id: Mapped[int] = mapped_column(
        Integer,
        unique=True,
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        index=True,
    )

    last_modified: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    price_change_number: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    short_description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    is_free: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    release_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    header_image: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    review_score: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    review_score_desc: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    total_positive: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    total_negative: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    total_reviews: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    genres: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    categories: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    developers: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    publishers: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    metadata_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    metadata_available: Mapped[bool | None] = mapped_column(
        Boolean,
        nullable=True,
    )

    __table_args__ = (
        Index(
            "ix_games_name_lower_trgm",
            func.lower(name).label("name_lower"),
            postgresql_using="gin",
            postgresql_ops={"name_lower": "gin_trgm_ops"},
        ),
        Index(
            "ix_games_review_eligible_search_document",
            game_search_document().label("search_document"),
            postgresql_using="gin",
            postgresql_where=total_reviews >= literal_column("100"),
        ),
    )

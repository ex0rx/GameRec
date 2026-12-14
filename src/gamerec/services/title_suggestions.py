"""Indexed literal title lookup, independent of semantic search and user data."""

import re

from sqlalchemy import Select, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game
from gamerec.schemas.title_suggestions import TitleSuggestion


def eligible_title_query(query: str) -> bool:
    """Avoid patterns without an extractable three-character alphanumeric run."""
    return len(query.strip()) >= 3 and re.search(r"[^\W_]{3}", query) is not None


def title_suggestions_statement(query: str, limit: int = 8) -> Select:
    if type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError("limit must be an integer between 1 and 8")
    clean = query.strip().lower()
    if len(query) > 500:
        raise ValueError("query must contain at most 500 characters")
    if not eligible_title_query(clean):
        raise ValueError("query is unsuitable for indexed title matching")
    title = func.lower(Game.name)
    return (
        select(Game.steam_app_id, Game.name)
        .where(title.contains(clean, autoescape=True))
        .order_by(
            case(
                (title == clean, 0),
                (title.startswith(clean, autoescape=True), 1),
                else_=2,
            ),
            func.coalesce(Game.total_reviews, 0).desc(),
            title,
            Game.steam_app_id,
        )
        .limit(limit)
        .execution_options(autoflush=False)
    )


async def get_title_suggestions(
    db: AsyncSession, query: str, limit: int = 8
) -> list[TitleSuggestion]:
    if type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError("limit must be an integer between 1 and 8")
    if len(query) > 500:
        raise ValueError("query must contain at most 500 characters")
    if not eligible_title_query(query):
        return []
    rows = (await db.execute(title_suggestions_statement(query, limit))).all()
    return [TitleSuggestion.model_validate(row) for row in rows]

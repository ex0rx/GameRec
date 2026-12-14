"""Conservative expansion of search terms supported by the local benchmark."""

import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game

_SOULSLIKE = re.compile(r"\bsoulslike\b", re.IGNORECASE)


def expand_search_terms(query: str) -> str:
    """Expand a complete genre term while preserving the rest of the query."""
    if any(quote in query for quote in ('"', "“", "”")):
        return query
    return _SOULSLIKE.sub("Souls-like action game", query)


async def prepare_search_query(db: AsyncSession, query: str) -> str:
    """Protect exact catalogue titles before passing an expanded query downstream."""
    clean = query.strip()
    expanded = expand_search_terms(clean)
    if expanded == clean:
        return clean
    title = func.lower(Game.name)
    name = clean.lower()
    # The prefix predicate lets PostgreSQL use the existing trigram title index.
    exact_title = select(Game.steam_app_id).where(
        title == name, title.startswith(name, autoescape=True)
    )
    if await db.scalar(select(exact_title.exists()).execution_options(autoflush=False)):
        return clean
    return expanded

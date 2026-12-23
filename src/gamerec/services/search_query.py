"""Conservative expansion of search terms supported by the local benchmark."""

import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.models.game import Game

_SOULSLIKE = re.compile(r"\bsoulslike\b", re.IGNORECASE)
_QUERY_OPERATORS = re.compile(
    r'["“”]|\b(?:no|not|without|excluding|except|avoid|or)\b', re.IGNORECASE
)
_REVIEW_QUALIFIER = r"(?:(?:highly|top)[\s-]+rated|(?:highly|well|best)[\s-]+reviewed)"
_POSITIVE_REVIEW_MODIFIER = re.compile(
    rf"^{_REVIEW_QUALIFIER}(?:\s+and\s+{_REVIEW_QUALIFIER})?\s+"
    r"|\s+with (?:very positive|positive|good|great|strong) (?:user )?reviews[.!?]?$",
    re.IGNORECASE,
)


def has_query_operators(query: str) -> bool:
    return _QUERY_OPERATORS.search(query) is not None


def review_search_topic(query: str) -> str | None:
    """Extract the gameplay topic when ratings were explicitly requested."""
    query = query.strip()
    if has_query_operators(query):
        return None
    topic = _POSITIVE_REVIEW_MODIFIER.sub("", query).strip()
    return topic if topic and topic != query else None


def expand_search_terms(query: str) -> str:
    """Expand a complete genre term while preserving the rest of the query."""
    if any(quote in query for quote in ('"', "“", "”")):
        return query
    return _SOULSLIKE.sub("Souls-like action game", query)


async def has_exact_search_title(db: AsyncSession, query: str) -> bool:
    title = func.lower(Game.name)
    name = query.lower()
    # The prefix predicate lets PostgreSQL use the existing trigram title index.
    exact_title = select(Game.steam_app_id).where(
        title == name, title.startswith(name, autoescape=True)
    )
    return bool(
        await db.scalar(select(exact_title.exists()).execution_options(autoflush=False))
    )


async def prepare_search_query(db: AsyncSession, query: str) -> str:
    """Protect exact catalogue titles before passing an expanded query downstream."""
    clean = query.strip()
    expanded = expand_search_terms(clean)
    if expanded == clean or await has_exact_search_title(db, clean):
        return clean
    return expanded

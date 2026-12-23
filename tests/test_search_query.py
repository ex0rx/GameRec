from unittest.mock import AsyncMock

import pytest

from gamerec.services.search_query import (
    expand_search_terms,
    prepare_search_query,
    review_search_topic,
)


@pytest.mark.parametrize(
    ("query", "topic"),
    [
        ("highly rated co-op roguelikes", "co-op roguelikes"),
        ("highly reviewed story rich games", "story rich games"),
        ("highly rated and highly reviewed RPGs", "RPGs"),
        ("well-reviewed competitive shooters", "competitive shooters"),
        ("farming sims with very positive reviews", "farming sims"),
        ('"Highly Rated"', None),
        ("not highly rated games", None),
        ("highly rated games or new releases", None),
        ("good co-op games", None),
        ("highly rated", None),
    ],
)
def test_only_explicit_review_qualifiers_change_the_topic(query, topic):
    assert review_search_topic(query) == topic


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("soulslike", "Souls-like action game"),
        ("(SOULSLIKE), co-op", "(Souls-like action game), co-op"),
        (
            "single-player soulslike with precise dodging",
            "single-player Souls-like action game with precise dodging",
        ),
        ('"Soulslike" co-op', '"Soulslike" co-op'),
        ("“Soulslike”", "“Soulslike”"),
        ("soulslikerunner", "soulslikerunner"),
        (
            "competitive FPS with ranked multiplayer",
            "competitive FPS with ranked multiplayer",
        ),
        ("fps", "fps"),
        ("turn based rpg", "turn based rpg"),
        ("", ""),
    ],
)
def test_only_measured_genre_term_is_expanded(query, expected):
    assert expand_search_terms(query) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("title_exists", [True, False])
async def test_preparation_checks_exact_case_insensitive_title(title_exists):
    db = AsyncMock()
    db.scalar.return_value = title_exists
    result = await prepare_search_query(db, "  A SOULSLIKE adventure  ")
    expected = (
        "A SOULSLIKE adventure"
        if title_exists
        else "A Souls-like action game adventure"
    )
    assert result == expected
    statement = db.scalar.call_args.args[0]
    assert "lower(games.name)" in str(statement)
    assert "LIKE" in str(statement)
    assert (
        list(statement.compile().params.values())[:2] == ["a soulslike adventure"] * 2
    )


@pytest.mark.asyncio
async def test_no_database_lookup_for_unchanged_query():
    db = AsyncMock()
    assert await prepare_search_query(db, "  FPS Chess  ") == "FPS Chess"
    assert await prepare_search_query(db, "  ") == ""
    db.scalar.assert_not_awaited()

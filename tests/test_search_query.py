from unittest.mock import AsyncMock

import pytest

from gamerec.services.search_query import expand_search_terms, prepare_search_query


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

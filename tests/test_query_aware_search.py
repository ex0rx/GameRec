from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, sentinel

import pytest

from gamerec.services import query_aware_search as service
from gamerec.services.hybrid_user_recommendation import CandidateRankingMetadata
from gamerec.services.search_filters import SearchFilters


def game(app_id: int, score: float = 0.0) -> dict:
    return {"steam_app_id": app_id, "name": f"Game {app_id}", "score": score}


def metadata(
    app_id: int,
    *,
    genres: list[str] | None = None,
    categories: list[str] | None = None,
    reviews: int = 500,
) -> CandidateRankingMetadata:
    return CandidateRankingMetadata(
        steam_app_id=app_id,
        genres=genres,
        categories=categories,
        total_reviews=reviews,
        total_positive=reviews // 2,
        total_negative=reviews // 2,
        release_date=None,
    )


@pytest.mark.parametrize(
    ("query", "field", "label"),
    [
        ("RPG", "genres", "RPG"),
        (" role-playing games ", "genres", "RPG"),
        ("SIMULATION", "genres", "Simulation"),
        ("Strategy", "genres", "Strategy"),
        ("Multi-player", "categories", "Multi-player"),
        ("co-op", "categories", "Online Co-op"),
        ("cooperative", "categories", "Co-op"),
    ],
)
def test_standalone_maps_to_verified_labels(query, field, label):
    intent = service.interpret_query(query)
    assert intent.standalone is not None
    assert intent.standalone.field == field
    assert label in intent.standalone.labels


@pytest.mark.parametrize(
    "query",
    [
        "fps",
        "competitive fps",
        "story driven shooter",
        "simulationist",
        '"co-op"',
        "no multiplayer RPG",
    ],
)
def test_rejects_unverified_or_negated_metadata_signals(query):
    assert service.interpret_query(query) == service.SearchIntent(None, ())


def test_mixed_constraints_are_evidence_only():
    intent = service.interpret_query("Turn-based fantasy RPG with co-op")
    assert intent.standalone is None
    assert {match.field for match in intent.hints} == {"genres", "categories"}
    assert not service.label_matches(metadata(1, genres=["Action"]), intent.hints[0])


def test_normalizes_punctuation_without_fuzzy_word_replacement():
    assert service.canonical_words(" Counter–Strike  2! ") == "counter strike 2"
    assert service.canonical_words("Monster Hunter: World™") == "monster hunter world"


@pytest.fixture
def calls(monkeypatch):
    all_metadata = {
        1: metadata(1, genres=["Action"], categories=["Single-player"]),
        2: metadata(2, genres=["RPG"], categories=["Online Co-op"]),
        3: metadata(3, genres=["RPG"], reviews=50),
        4: metadata(4),
    }
    collaborators = SimpleNamespace(
        title_statement=Mock(return_value=sentinel.title),
        genre_statement=Mock(return_value=sentinel.genre),
        catalogue=AsyncMock(return_value=[]),
        metadata=AsyncMock(
            side_effect=lambda _, ids: {
                key: all_metadata[key] for key in ids if key in all_metadata
            }
        ),
        embeddings=AsyncMock(return_value=[0.5]),
        semantic=AsyncMock(
            return_value=[game(1, 0.8), game(2, 0.7), game(3, 0.9), game(4, 0.6)]
        ),
        lexical=AsyncMock(return_value=[]),
        max_reviews=AsyncMock(return_value=1000),
        prepare=AsyncMock(side_effect=lambda _, query: query),
    )
    for suffix, attribute in (
        ("exact_title_statement", "title_statement"),
        ("metadata_statement", "genre_statement"),
        ("read_catalogue_candidates", "catalogue"),
        ("get_candidate_ranking_metadata", "metadata"),
        ("get_query_embedding", "embeddings"),
        ("search_games_by_embedding", "semantic"),
        ("bounded_lexical_evidence", "lexical"),
        ("get_total_max_reviews", "max_reviews"),
        ("prepare_search_query", "prepare"),
    ):
        monkeypatch.setattr(service, suffix, getattr(collaborators, attribute))
    return collaborators


@pytest.mark.asyncio
async def test_title_is_first_and_duplicate_candidates_appear_once(calls):
    calls.catalogue.return_value = [game(2)]
    result = await service.query_aware_search_games(
        sentinel.db, sentinel.client, "Game 2"
    )
    assert result.route == "title"
    assert [row.steam_app_id for row in result.ranked] == [2, 1, 4]
    assert result.ranked[0].hybrid_score == 1.0
    assert result.ranked[0].similarity_score == 0.7
    assert result.eligible_ids == {1, 2, 4}
    calls.lexical.assert_not_awaited()


@pytest.mark.asyncio
async def test_verified_genre_works_without_a_vector(calls):
    calls.catalogue.side_effect = [[], [game(2), game(3)]]
    result = await service.query_aware_search_games(
        sentinel.db, sentinel.client, "RPG", top_k=1
    )
    assert result.route == "metadata"
    assert [row.steam_app_id for row in result.ranked] == [2]
    assert result.eligible_ids == {2}
    assert result.ranked[0].similarity_score == 0.0
    calls.embeddings.assert_not_awaited()
    calls.semantic.assert_not_awaited()


@pytest.mark.asyncio
async def test_descriptive_query_preserved_missing_metadata_still_eligible(calls):
    query = "turn based RPG with co-op and progression"
    calls.lexical.return_value = [game(2, 0.3)]
    result = await service.query_aware_search_games(sentinel.db, sentinel.client, query)
    assert result.route == "descriptive"
    assert result.processed_query == query
    calls.embeddings.assert_awaited_once_with(query)
    calls.lexical.assert_awaited_once_with(sentinel.db, query, {1, 2, 4})
    assert 4 in {row.steam_app_id for row in result.ranked}
    assert result.eligible_ids == {1, 2, 4}


@pytest.mark.asyncio
async def test_explicit_filters_apply_to_every_source(calls):
    calls.catalogue.return_value = [game(1)]
    filters = SearchFilters(
        genres=["rpg"], categories=["online co-op"], min_reviews=100
    )
    result = await service.query_aware_search_games(
        sentinel.db, sentinel.client, "Game 1", filters=filters
    )
    assert result.route == "descriptive"
    assert [row.steam_app_id for row in result.ranked] == [2]


@pytest.mark.asyncio
async def test_semantic_fallback_keeps_unsupported_genre_terms(calls):
    result = await service.query_aware_search_games(sentinel.db, sentinel.client, "fps")
    assert result.route == "descriptive"
    assert result.processed_query == "fps"
    calls.genre_statement.assert_not_called()
    calls.lexical.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_inputs_fail_before_any_retrieval(calls):
    for query, top_k in [(" ", 20), ("fps", 0), ("fps", 101), ("fps", True)]:
        with pytest.raises(ValueError):
            await service.query_aware_search_games(
                sentinel.db, sentinel.client, query, top_k=top_k
            )
    calls.catalogue.assert_not_awaited()
    calls.embeddings.assert_not_awaited()

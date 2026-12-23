from unittest.mock import AsyncMock, sentinel

import pytest
from sqlalchemy.dialects import postgresql

from gamerec.services import experimental_search as service
from gamerec.services.hybrid_user_recommendation import CandidateRankingMetadata
from gamerec.services.search_filters import SearchFilters
from gamerec.services.vector_store import SimilarGame


def row(app_id: int, score: float = 0.5) -> SimilarGame:
    return {"steam_app_id": app_id, "name": f"Game {app_id}", "score": score}


def catalogue_item(
    app_id: int, *, reviews: int = 100, genre: str = "Action"
) -> CandidateRankingMetadata:
    return CandidateRankingMetadata(app_id, reviews, reviews, 0, [genre], ["Co-op"])


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Competitive FPS with co-op", "Competitive first person shooter with co-op"),
        ("80fps game", "80fps game"),
        ('"FPS Chess"', '"FPS Chess"'),
        ("soulslike", "soulslike"),
    ],
)
def test_lexical_query_preparation(query, expected):
    assert service.lexical_query_text(query) == expected


def test_genre_query_uses_non_title_evidence_and_keeps_literal_exact_title():
    short = service.lexical_candidates_statement("FPS")
    title = service.lexical_candidates_statement("FPS Chess")
    sql = str(short.compile(dialect=postgresql.dialect()))
    assert sql.count(" @@ ") == 2
    assert "UNION ALL" in sql
    assert "total_reviews >=" in sql
    assert "ORDER BY" in sql
    assert "first person shooter" in short.compile().params.values()
    assert "fps chess" in title.compile().params.values()


@pytest.mark.parametrize(
    ("query", "limit", "reviews"),
    [(" ", 20, 100), ("query", 0, 100), ("query", 201, 100), ("query", 20, -1)],
)
def test_invalid_lexical_inputs_rejected_query_side(query, limit, reviews):
    with pytest.raises(ValueError):
        service.lexical_candidates_statement(query, limit, reviews)


def test_rrf_counts_each_id_once_per_channel_and_keeps_solo_sources():
    scores = service.reciprocal_rank_fusion([2, 2, 3], [2, 4])
    assert scores == {2: 1.0, 3: pytest.approx(61 / 124), 4: pytest.approx(61 / 124)}
    assert service.reciprocal_rank_fusion([], []) == {}


@pytest.mark.asyncio
async def test_hybrid_scores_and_filters_use_same_eligibility_for_both_channels(
    monkeypatch,
):
    lexical = [row(i) for i in (1, 2, 3, 4, 5)]
    semantic = [row(i, score) for i, score in [(3, 0.8), (6, 0.7), (7, 0.6)]]
    get_lexical = AsyncMock(
        return_value=service.LexicalSearchResult(lexical, frozenset({1, 4, 5}))
    )
    get_semantic = AsyncMock(return_value=semantic)
    get_metadata = AsyncMock(
        return_value={
            1: catalogue_item(1),
            2: catalogue_item(2),
            3: catalogue_item(3),
            4: catalogue_item(4, reviews=99),
            5: catalogue_item(5, genre="RPG"),
            6: catalogue_item(6),
            # ID 7 has no SQL metadata.
        }
    )
    monkeypatch.setattr(service, "retrieve_lexical_candidates", get_lexical)
    monkeypatch.setattr(service, "search_games_by_embedding", get_semantic)
    monkeypatch.setattr(service, "get_candidate_ranking_metadata", get_metadata)
    monkeypatch.setattr(service, "get_total_max_reviews", AsyncMock(return_value=100))
    result = await service.experimental_search_games(
        sentinel.db,
        sentinel.qdrant,
        "fps",
        [0.0],
        mode="hybrid",
        top_k=4,
        filters=SearchFilters(genres=["action"], categories=["CO-OP"]),
    )
    assert result.retrieved_ids == frozenset(range(1, 8))
    assert result.lexical_eligible_ids == {1, 2, 3}
    assert result.semantic_eligible_ids == {3, 6}
    assert result.exact_title_ids == {1}
    assert [item.steam_app_id for item in result.ranked] == [1, 3, 2, 6]
    assert [item.similarity_score for item in result.ranked] == [0.0, 0.8, 0.0, 0.7]
    assert result.ranked[0].hybrid_score == 1.0
    assert result.ranked[0].hybrid_score > result.ranked[1].hybrid_score
    assert result.ranked[2].hybrid_score == result.ranked[3].hybrid_score
    get_semantic.assert_awaited_once_with(sentinel.qdrant, [0.0], 1000)
    get_metadata.assert_awaited_once_with(sentinel.db, [3, 6, 7, 1, 2, 4, 5])


@pytest.mark.asyncio
async def test_lexical_ranking_works_without_qdrant_and_ignores_popularity_order(
    monkeypatch,
):
    monkeypatch.setattr(
        service,
        "retrieve_lexical_candidates",
        AsyncMock(
            return_value=service.LexicalSearchResult([row(4), row(5)], frozenset())
        ),
    )
    get_semantic = AsyncMock()
    monkeypatch.setattr(service, "search_games_by_embedding", get_semantic)
    monkeypatch.setattr(
        service,
        "get_candidate_ranking_metadata",
        AsyncMock(
            return_value={
                4: catalogue_item(4),
                5: catalogue_item(5, reviews=999_999),
            }
        ),
    )
    monkeypatch.setattr(
        service, "get_total_max_reviews", AsyncMock(return_value=999_999)
    )
    result = await service.experimental_search_games(
        sentinel.db, sentinel.qdrant, "prompt", None, mode="lexical"
    )
    assert [item.steam_app_id for item in result.ranked] == [4, 5]
    assert all(item.similarity_score == 0 for item in result.ranked)
    assert result.ranked[1].popularity_score == pytest.approx(1.0)
    assert result.semantic_candidates == []
    get_semantic.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_pool_skips_global_metadata_and_dependency_error_propagates(
    monkeypatch,
):
    get_lexical = AsyncMock(return_value=service.LexicalSearchResult([], frozenset()))
    monkeypatch.setattr(service, "retrieve_lexical_candidates", get_lexical)
    get_max_reviews = AsyncMock()
    monkeypatch.setattr(service, "get_total_max_reviews", get_max_reviews)
    result = await service.experimental_search_games(
        sentinel.db, sentinel.qdrant, "test", None, mode="lexical"
    )
    assert result.ranked == []
    assert result.retrieved_ids == frozenset()
    get_max_reviews.assert_not_awaited()
    get_lexical.side_effect = OSError("database unavailable")
    with pytest.raises(OSError, match="database unavailable"):
        await service.experimental_search_games(
            sentinel.db, sentinel.qdrant, "test", None, mode="lexical"
        )

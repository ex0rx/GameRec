"""Search ranking uses one Qdrant pool and batched Phase 8 metadata helpers."""

from math import log1p
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gamerec.services import hybrid_search
from gamerec.services.discover_tags import detect_tag_intent
from gamerec.services.hybrid_user_recommendation import (
    calculate_review_quality,
)

pytestmark = pytest.mark.asyncio


def candidate(app_id, similarity, name="Game"):
    return {"steam_app_id": app_id, "score": similarity, "name": name}


def metadata_row(app_id, reviews, positive):
    return SimpleNamespace(
        steam_app_id=app_id,
        total_reviews=reviews,
        total_positive=positive,
        total_negative=reviews - positive,
        genres=None,
        categories=None,
        release_date=None,
    )


@pytest.fixture
def qdrant_search(monkeypatch):
    search = AsyncMock()
    monkeypatch.setattr(hybrid_search, "search_games_by_embedding", search)
    return search


async def test_scores_filtering_batch_reads_and_top_k(fake_db, qdrant_search):
    qdrant_search.return_value = [
        candidate(3, 0.95, "Too few reviews"),
        candidate(1, 0.8, "First"),
        candidate(2, 0.7, "Second"),
    ]
    fake_db.execute.side_effect = [
        SimpleNamespace(
            fetchall=lambda: [
                metadata_row(1, 100, 90),
                metadata_row(2, 1000, 900),
                metadata_row(3, 10, 9),
            ]
        ),
        SimpleNamespace(scalar_one=lambda: 1000),
    ]
    embedding = [1.0] + [0.0] * 383

    client = object()
    result = await hybrid_search.hybrid_search_games(
        fake_db, client, embedding, top_k=1
    )

    qdrant_search.assert_awaited_once_with(client, embedding, 1000)
    assert len(result.raw_candidates) == 3
    assert result.eligible_count == 2
    assert result.eligible_ids == {1, 2}
    assert result.missing_metadata_ids == set()
    assert len(result.ranked) == 1
    winner = result.ranked[0]
    expected_popularity = log1p(100) / log1p(1000)
    expected_quality = calculate_review_quality(90, 10, 100)
    assert winner.steam_app_id == 1
    assert winner.similarity_score == 0.8
    assert winner.popularity_score == pytest.approx(expected_popularity)
    assert winner.review_quality == pytest.approx(expected_quality)
    assert winner.hybrid_score == pytest.approx(
        0.70 * 0.8 + 0.15 * expected_popularity + 0.15 * expected_quality
    )
    assert fake_db.execute.await_count == 2


async def test_empty_pool_does_not_query_postgres(fake_db, qdrant_search):
    qdrant_search.return_value = []
    result = await hybrid_search.hybrid_search_games(fake_db, object(), [0.0] * 384)
    assert result.raw_candidates == []
    assert result.ranked == []
    assert result.eligible_count == 0
    fake_db.execute.assert_not_awaited()


async def test_tag_candidates_recover_games_outside_vector_pool_and_respect_filters(
    fake_db, qdrant_search
):
    qdrant_search.return_value = [candidate(1, 0.95, "Story in the title")]
    witcher = metadata_row(292030, 90000, 88000)
    witcher.genres = ["RPG"]
    spider_man = metadata_row(1817070, 0, 0)
    spider_man.total_reviews = None
    fake_db.execute.side_effect = [
        SimpleNamespace(
            fetchall=lambda: [metadata_row(1, 50000, 48000), witcher, spider_man]
        ),
        SimpleNamespace(scalar_one=lambda: 100000),
    ]

    result = await hybrid_search.hybrid_search_games(
        fake_db,
        object(),
        [0.0] * 384,
        tag_intent=detect_tag_intent("story-rich RPG with choices"),
        filters=hybrid_search.SearchFilters(
            genres=["RPG", "Action"], min_reviews=50000
        ),
    )

    assert [game.steam_app_id for game in result.ranked] == [292030, 1817070]
    assert result.ranked[0].matched_tags == ("Story Rich", "Choices Matter")
    assert result.ranked[1].matched_tags == ("Story Rich",)
    assert result.ranked[0].similarity_score == 0
    assert 1174180 in result.missing_metadata_ids
    assert qdrant_search.await_count == 1
    assert fake_db.execute.await_count == 2


@pytest.mark.parametrize(
    "query", ["competitive shooter", "competitive FPS", "PvP shooters"]
)
async def test_competitive_shooters_use_verified_multiplayer_evidence(
    fake_db, qdrant_search, query
):
    qdrant_search.return_value = [candidate(550, 0.99, "Left 4 Dead 2")]
    fake_db.execute.side_effect = [
        SimpleNamespace(
            fetchall=lambda: [
                metadata_row(550, 700000, 660000),
                metadata_row(730, 4000000, 3500000),
                metadata_row(1172470, 1000000, 750000),
            ]
        ),
        SimpleNamespace(scalar_one=lambda: 4000000),
    ]

    result = await hybrid_search.hybrid_search_games(
        fake_db, object(), [0.0] * 384, tag_intent=detect_tag_intent(query)
    )

    assert [game.steam_app_id for game in result.ranked] == [730, 1172470, 550]
    assert "Competitive" in result.ranked[0].matched_tags
    assert "PvP" in result.ranked[1].matched_tags
    assert "Competitive" not in result.ranked[1].matched_tags
    assert result.ranked[2].matched_tags == ()
    assert qdrant_search.await_count == 1


@pytest.mark.parametrize("tagged", [False, True])
@pytest.mark.parametrize("explicit", [False, True])
async def test_review_preference_promotes_established_positive_matches(
    fake_db, qdrant_search, tagged, explicit
):
    qdrant_search.return_value = [
        candidate(730, 0.81),
        candidate(2073850, 0.8),
        candidate(578080, 0.84),
        candidate(999, 0.1),
    ]
    rows = [
        metadata_row(730, 100000, 94000),
        metadata_row(2073850, 2000, 1960),
        metadata_row(578080, 9000000, 4950000),
        metadata_row(999, 10000000, 9990000),
    ]
    fake_db.execute.side_effect = [
        SimpleNamespace(fetchall=lambda: rows),
        SimpleNamespace(scalar_one=lambda: 10000000),
    ]
    intent = detect_tag_intent("competitive shooter") if tagged else None

    preferred = await hybrid_search.hybrid_search_games(
        fake_db,
        object(),
        [0.0] * 384,
        tag_intent=intent,
        prefer_review_quality=explicit,
        descriptive_query="competitive shooter",
    )

    assert preferred.ranked[0].steam_app_id == 730
    assert preferred.ranked[-1].steam_app_id == 999


async def test_matching_vector_title_keeps_the_existing_ranking(fake_db, qdrant_search):
    qdrant_search.return_value = [candidate(1, 0.85, "Exact Game"), candidate(2, 0.8)]
    fake_db.execute.side_effect = [
        SimpleNamespace(
            fetchall=lambda: [
                metadata_row(1, 4000, 2800),
                metadata_row(2, 100000, 99000),
            ]
        ),
        SimpleNamespace(scalar_one=lambda: 100000),
    ] * 2

    baseline = await hybrid_search.hybrid_search_games(fake_db, object(), [0.0] * 384)
    exact = await hybrid_search.hybrid_search_games(
        fake_db, object(), [0.0] * 384, descriptive_query="exact game"
    )

    assert exact.ranked == baseline.ranked


async def test_rated_coop_search_prioritises_verified_coop_without_a_tag_match(
    fake_db, qdrant_search
):
    qdrant_search.return_value = [candidate(1, 0.95), candidate(2, 0.7)]
    cooperative = metadata_row(2, 1000, 890)
    cooperative.categories = ["Online Co-op"]
    fake_db.execute.side_effect = [
        SimpleNamespace(fetchall=lambda: [metadata_row(1, 1000, 950), cooperative]),
        SimpleNamespace(scalar_one=lambda: 1000),
    ]
    intent = detect_tag_intent("co-op roguelikes", allow_cooperative_only=True)
    assert intent is not None and intent.tags == ()

    result = await hybrid_search.hybrid_search_games(
        fake_db, object(), [0.0] * 384, tag_intent=intent, prefer_review_quality=True
    )

    assert [game.steam_app_id for game in result.ranked] == [2, 1]


@pytest.mark.parametrize(
    ("query", "is_rpg"),
    [
        ("Open-world RPG with deep character progression and a strong story", True),
        ("open-world games with build variety and a good narrative", False),
        ("story-driven open world role-playing games with skill trees", True),
        ("a good story and character builds in a huge world", False),
    ],
)
async def test_composed_discover_query_recognises_independent_features(query, is_rpg):
    intent = detect_tag_intent(query)

    assert intent is not None and intent.combines_world_features
    assert set(intent.tags) == {"Story Rich", "Open World", "Character Progression"}
    assert ("RPG" in intent.genres) is is_rpg


async def test_composed_matches_recover_games_and_keep_relevant_semantic_results(
    fake_db, qdrant_search
):
    qdrant_search.return_value = [
        candidate(1174180, 0.25, "Red Dead Redemption 2"),
        candidate(999, 0.98, "Strong description with sparse Store tags"),
    ]
    sparse_game = metadata_row(999, 7000, 6300)
    sparse_game.genres = ["RPG"]
    rows = [
        sparse_game,
        metadata_row(292030, 820000, 785000),
        metadata_row(1091500, 900000, 800000),
        metadata_row(1174180, 850000, 790000),
    ]
    fake_db.execute.side_effect = [
        SimpleNamespace(fetchall=lambda: rows),
        SimpleNamespace(scalar_one=lambda: 1000000),
    ]
    intent = detect_tag_intent(
        "Open-world RPG with deep character progression and a strong story"
    )

    result = await hybrid_search.hybrid_search_games(
        fake_db, object(), [0.0] * 384, tag_intent=intent
    )

    assert {game.steam_app_id for game in result.ranked[:2]} == {292030, 1091500}
    assert all(
        set(game.matched_tags)
        == {"Story Rich", "Open World", "Character Progression", "RPG"}
        for game in result.ranked[:2]
    )
    assert result.ranked[2].steam_app_id == 999
    assert result.ranked[2].matched_tags == ("RPG",)
    assert result.ranked[3].matched_tags == ("Story Rich", "Open World")


async def test_missing_metadata_and_review_filter_are_distinct(fake_db, qdrant_search):
    qdrant_search.return_value = [candidate(1, 0.9), candidate(2, 0.8)]
    fake_db.execute.return_value = SimpleNamespace(
        fetchall=lambda: [metadata_row(2, 5, 5)]
    )
    result = await hybrid_search.hybrid_search_games(fake_db, object(), [0.0] * 384)
    assert result.missing_metadata_ids == {1}
    assert result.eligible_ids == set()
    assert result.ranked == []
    fake_db.execute.assert_awaited_once()


async def test_deterministic_ties_and_configurable_weights(fake_db, qdrant_search):
    qdrant_search.return_value = [
        candidate(3, 0.6),
        candidate(2, 0.7),
        candidate(1, 0.7),
    ]
    fake_db.execute.side_effect = [
        SimpleNamespace(
            fetchall=lambda: [
                metadata_row(1, 0, 0),
                metadata_row(2, 0, 0),
                metadata_row(3, 0, 0),
            ]
        ),
        SimpleNamespace(scalar_one=lambda: 0),
    ]
    result = await hybrid_search.hybrid_search_games(
        fake_db,
        object(),
        [0.0] * 384,
        min_total_reviews=0,
        similarity_weight=0.0,
        popularity_weight=1.0,
        review_quality_weight=0.0,
    )
    assert [game.steam_app_id for game in result.ranked] == [1, 2, 3]
    assert all(game.hybrid_score == 0.0 for game in result.ranked)


@pytest.mark.parametrize(
    "overrides",
    [
        {"similarity_weight": -0.1, "popularity_weight": 0.95},
        {"similarity_weight": float("nan")},
        {"review_quality_weight": float("inf")},
        {"similarity_weight": 0.5},
        {"candidate_k": 1001},
        {"top_k": 0},
        {"min_total_reviews": -1},
    ],
)
async def test_invalid_options_do_no_io(fake_db, qdrant_search, overrides):
    with pytest.raises(ValueError):
        await hybrid_search.hybrid_search_games(
            fake_db, object(), [0.0] * 384, **overrides
        )
    qdrant_search.assert_not_awaited()
    fake_db.execute.assert_not_awaited()

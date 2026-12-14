from datetime import date
from math import log2
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from gamerec.core.config import settings
from gamerec.scripts import evaluate_recommendation_quality as evaluator
from gamerec.services import user_recommendation as retrieval
from gamerec.services.hybrid_user_recommendation import (
    CandidateRankingMetadata,
    UserGameAffinityMetadata,
)
from gamerec.services.recommendation_quality import (
    METRIC_KEYS,
    holdout_metrics,
    macro_average_metrics,
    split_holdout,
)
from gamerec.services.user_profile import UserGameProfile, construct_profile_vector


def test_holdout_is_seeded_and_only_excludes_owned_targets_from_training():
    owned = list(range(1, 22))
    positives = [*range(1, 21), 20, 1000]
    split = split_holdout(owned, positives, account_key="test-account", seed=4)

    assert split is not None
    assert split == split_holdout(
        reversed(owned), reversed(positives), account_key="test-account", seed=4
    )
    assert split != split_holdout(owned, positives, account_key="test-account", seed=5)
    assert split != split_holdout(owned, positives, account_key="other-account", seed=4)
    assert len(split.target_ids) == 4
    assert split.target_ids <= set(range(1, 21))
    assert split.target_ids.isdisjoint(split.training_owned_ids)
    assert split.training_owned_ids == set(owned) - split.target_ids
    assert 21 in split.training_owned_ids  # Training ownership needs no usable vector.


def test_holdout_skips_insufficient_positives_and_preserves_three_for_training():
    positives = set(range(1, 6))
    assert (
        split_holdout(positives, [1, 2, 3, 4, 100], account_key="test-account") is None
    )
    assert split_holdout([], [], account_key="test-account") is None

    smallest = split_holdout(
        positives, positives, account_key="test-account", holdout_fraction=0.01
    )
    largest = split_holdout(
        positives, positives, account_key="test-account", holdout_fraction=0.99
    )
    assert smallest is not None and len(smallest.target_ids) == 1
    assert largest is not None and len(largest.training_owned_ids) == 3


@pytest.mark.parametrize("fraction", [0, -0.1, 1, float("nan"), float("inf")])
def test_holdout_rejects_invalid_fraction(fraction):
    with pytest.raises(ValueError, match="fraction"):
        split_holdout([], [], account_key="test-account", holdout_fraction=fraction)


def test_holdout_rejects_minimum_that_cannot_support_a_split():
    with pytest.raises(ValueError, match="Minimum positives"):
        split_holdout([], [], account_key="test-account", min_positives=3)


def test_holdout_metrics_deduplicate_before_cutoffs_and_use_all_targets_for_ideal():
    targets = {2, 9, 17, 23}
    ranking = [1, 1, 2, 2, *range(3, 25)]
    ideal_dcg = sum(1 / log2(rank + 2) for rank in range(4))

    assert holdout_metrics(iter(ranking), targets) == pytest.approx(
        {
            "recall_at_5": 1 / 4,
            "recall_at_10": 2 / 4,
            "recall_at_20": 3 / 4,
            "precision_at_10": 2 / 10,
            "ndcg_at_10": (1 / log2(3) + 1 / log2(10)) / ideal_dcg,
            "ndcg_at_20": (1 / log2(3) + 1 / log2(10) + 1 / log2(18)) / ideal_dcg,
            "hit_rate_at_10": 1.0,
        }
    )


def test_holdout_metrics_short_empty_and_unlabelled_rankings():
    short = holdout_metrics([2, 2], {2})
    assert short is not None
    assert short["precision_at_10"] == 0.1
    assert short["recall_at_20"] == short["ndcg_at_20"] == 1.0
    assert holdout_metrics([], {2}) == dict.fromkeys(METRIC_KEYS, 0.0)
    assert holdout_metrics([1, 3, 4], {2}) == dict.fromkeys(METRIC_KEYS, 0.0)
    assert holdout_metrics([2], set()) is None


def test_macro_average_is_an_equal_account_average_and_empty_is_null():
    first = holdout_metrics([1], {1})
    second = holdout_metrics([9], {2, 3, 4})
    assert first is not None and second is not None
    aggregate = macro_average_metrics([first, second])

    assert tuple(aggregate) == METRIC_KEYS
    assert aggregate["recall_at_10"] == 0.5
    assert aggregate["precision_at_10"] == 0.05
    assert aggregate["hit_rate_at_10"] == 0.5
    assert macro_average_metrics([]) == dict.fromkeys(METRIC_KEYS)


def test_prepare_training_filters_heldout_evidence_and_ablates_only_preferences(
    monkeypatch,
):
    monkeypatch.setattr(settings, "embeddings_vector_size", 2)
    history = [
        UserGameAffinityMetadata(1, 600, "liked", ["Action"], ["Co-op"]),
        UserGameAffinityMetadata(2, 400, "disliked", ["Strategy"], None),
        UserGameAffinityMetadata(3, 50, "liked", ["Indie"], None),
        UserGameAffinityMetadata(4, 99_999, "liked", ["Held-out genre"], None),
        UserGameAffinityMetadata(5, 400, None, ["Without vector"], None),
    ]
    vectors = {1: [1.0, 0.0], 2: [0.0, 1.0], 3: [1.0, 0.0], 4: [0.0, 1.0]}
    owned = frozenset({1, 2, 3, 5})
    full, full_profiles = evaluator.prepare_training(history, vectors, owned, "hybrid")
    ablated, ablated_profiles = evaluator.prepare_training(
        history, vectors, owned, "hybrid_without_preferences"
    )
    content, content_profiles = evaluator.prepare_training(
        history, vectors, owned, "content"
    )

    assert full == [history[0], history[1], history[2], history[4]]
    assert [item.steam_app_id for item in full_profiles] == [1, 2, 3]
    assert [item.steam_app_id for item in ablated_profiles] == [1, 2, 3]
    assert [item.preference for item in full] == ["liked", "disliked", "liked", None]
    assert all(item.preference is None for item in [*ablated, *ablated_profiles])
    assert [item.playtime_minutes for item in ablated] == [600, 400, 50, 400]
    assert [item.genres for item in ablated] == [item.genres for item in full]
    assert [item.vector for item in ablated_profiles] == [
        item.vector for item in full_profiles
    ]
    assert [item.steam_app_id for item in content] == [1, 2, 5]
    assert [item.steam_app_id for item in content_profiles] == [1, 2]
    assert construct_profile_vector(full_profiles, dimensions=2) != (
        construct_profile_vector(ablated_profiles, dimensions=2)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("with_seeds", [True, False])
async def test_prepared_seeds_keep_heldout_candidates_and_bypass_complete_history(
    monkeypatch,
    with_seeds,
):
    whole_history = AsyncMock(
        side_effect=AssertionError("Unexpected entire library read")
    )
    vectors = AsyncMock(return_value={10: [1.0, 0.0]})
    retrieve = AsyncMock(
        return_value=[
            {"steam_app_id": 1, "score": 1.0},
            {"steam_app_id": 10, "score": 1.0},
        ]
    )
    monkeypatch.setattr(retrieval, "get_representative_seed_games", whole_history)
    monkeypatch.setattr(retrieval, "get_user_recommendation_candidates", retrieve)
    monkeypatch.setattr(retrieval, "fetch_game_vectors", vectors)
    seeds = [UserGameProfile(1, [1.0, 0.0], 500, "liked")] if with_seeds else []
    db = object()

    found = await retrieval.get_multi_source_recommendation_candidates(
        db, object(), "test-account", [1.0, 0.0], {1}, seed_games=seeds
    )

    assert [item["steam_app_id"] for item in found.candidates] == [10]
    assert found.seed_ids == ([1] if with_seeds else [])
    assert retrieve.await_count == (2 if with_seeds else 1)
    whole_history.assert_not_awaited()
    vectors.assert_awaited_once_with(db, [10])


@pytest.mark.asyncio
async def test_content_baseline_applies_review_floor_then_breaks_similarity_ties(
    monkeypatch,
):
    monkeypatch.setattr(
        evaluator, "construct_profile_vector", Mock(return_value=[1.0, 0.0])
    )
    generation = AsyncMock(
        return_value=SimpleNamespace(
            candidates=[
                {"steam_app_id": 40, "name": "Below review floor", "score": 1.0},
                {"steam_app_id": 30, "name": "Thirty", "score": 0.9},
                {"steam_app_id": 20, "name": "Twenty", "score": 0.9},
                {"steam_app_id": 50, "name": "Missing metadata", "score": 1.0},
            ]
        )
    )
    metadata = AsyncMock(
        return_value={
            appid: CandidateRankingMetadata(appid, review_count, None, None, None, None)
            for appid, review_count in [(20, 500), (30, 1000), (40, 499)]
        }
    )
    monkeypatch.setattr(
        evaluator, "get_multi_source_recommendation_candidates", generation
    )
    monkeypatch.setattr(evaluator, "get_candidate_ranking_metadata", metadata)
    db = object()
    client = object()

    ranked, coverage, timings = await evaluator.run_strategy(
        db,
        client,
        "content",
        [],
        [],
        frozenset({1}),
        frozenset({20, 40}),
        date(2026, 11, 19),
    )

    assert [item["steam_app_id"] for item in ranked] == [20, 30]
    assert coverage == 0.5
    assert all(value >= 0 for value in timings.values())
    generation.assert_awaited_once_with(
        db,
        client,
        "",
        [1.0, 0.0],
        {1},
        profile_candidate_k=evaluator.PROFILE_CANDIDATE_K,
        seed_candidate_k=evaluator.SEED_CANDIDATE_K,
        seed_games=[],
    )


@pytest.mark.asyncio
async def test_popularity_reuses_review_volume_scores_with_vector_and_index_gates(
    monkeypatch,
):
    monkeypatch.setattr(settings, "embeddings_vector_size", 2)
    monkeypatch.setattr(evaluator, "TOP_K", 2)
    rows = [
        (5, "Zero vector", [0.0, 0.0]),
        (6, "Not in index", [1.0, 0.0]),
        (20, "Twenty", [1.0, 0.0]),
        (30, "Thirty", [1.0, 0.0]),
        (40, "Below cut-off", [1.0, 0.0]),
    ]
    db = SimpleNamespace(
        execute=AsyncMock(return_value=Mock(all=Mock(return_value=rows)))
    )
    client = object()
    indexed = AsyncMock(return_value={20, 30, 40})
    metadata = AsyncMock(
        return_value={
            appid: CandidateRankingMetadata(appid, 1000, None, None, None, None)
            for appid in [20, 30]
        }
    )
    monkeypatch.setattr(evaluator, "indexed_ids", indexed)
    monkeypatch.setattr(evaluator, "get_candidate_ranking_metadata", metadata)
    monkeypatch.setattr(
        evaluator, "get_total_max_reviews", AsyncMock(return_value=1000)
    )

    ranked, coverage, _ = await evaluator.run_strategy(
        db,
        client,
        "popularity",
        [],
        [],
        frozenset({1}),
        frozenset({40}),
        date(2026, 11, 19),
    )

    query = db.execute.await_args.args[0].compile()
    assert "ORDER BY games.total_reviews DESC, games.steam_app_id" in str(query)
    assert set(query.params["steam_app_id_1"]) == {1}
    assert query.params["total_reviews_1"] == evaluator.MIN_TOTAL_REVIEWS
    indexed.assert_awaited_once_with(client, [6, 20, 30, 40])
    metadata.assert_awaited_once_with(db, [20, 30])
    assert [(item["steam_app_id"], item["popularity_score"]) for item in ranked] == [
        (20, 1.0),
        (30, 1.0),
    ]
    assert coverage == 1.0  # Full eligible universe includes the targets.


@pytest.mark.asyncio
async def test_evaluator_emits_empty_aggregate_and_timings_without_any_accounts(
    monkeypatch,
):
    audit = AsyncMock(
        return_value={"users": 0, "eligible_users": 0, "evaluated_users": 0}
    )
    history = AsyncMock(side_effect=AssertionError("Empty dataset has no history"))
    monkeypatch.setattr(evaluator, "audit_dataset", audit)
    monkeypatch.setattr(evaluator, "get_user_affinity_metadata", history)
    db = SimpleNamespace(
        scalars=AsyncMock(return_value=Mock(all=Mock(return_value=[])))
    )

    result = await evaluator.evaluate(
        db, object(), evaluator.parse_args([]), date(2026, 11, 19)
    )

    history.assert_not_awaited()
    assert result["audit"]["evaluated_users"] == 0
    assert result["cases"] == []
    assert result["skipped"] == {}
    assert tuple(result["strategies"]) == evaluator.STRATEGIES
    for strategy in result["strategies"].values():
        assert strategy["metrics"] == dict.fromkeys(METRIC_KEYS)
        assert strategy["retrieval_coverage"] is None
        assert strategy["timings"]["first"]["total_ms"]["count"] == 0

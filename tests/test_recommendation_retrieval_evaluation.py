from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gamerec.scripts import evaluate_recommendation_retrieval as runner
from gamerec.services import steam200k_retrieval as retrieval
from gamerec.services import user_recommendation
from gamerec.services.hybrid_user_recommendation import (
    CandidateRankingMetadata,
    UserGameAffinityMetadata,
)
from gamerec.services.recommendation_quality import HoldoutSplit
from gamerec.services.user_profile import UserGameProfile


def item(app_id, name=None):
    return {"steam_app_id": app_id, "name": name or str(app_id), "score": 1.0}


def test_phase6b_cohorts_are_disjoint_and_reproducible():
    users = list(range(30))
    actual = runner.partition(users, seed=42, development=10, test=12)
    assert actual == runner.partition(users, seed=42, development=10, test=12)
    assert actual != runner.partition(users, seed=43, development=10, test=12)
    assert len(actual["development"]) == 10
    assert len(actual["test"]) == 12
    assert set(actual["development"]).isdisjoint(actual["test"])
    assert users == list(range(30))


@pytest.mark.asyncio
async def test_candidate_limits_ownership_deduplication_and_profile_cosine(monkeypatch):
    vector_search = AsyncMock(
        side_effect=[
            [item(1), item(2, "profile target")],
            [item(2, "seed duplicate"), item(3), item(4)],
        ]
    )
    popularity = AsyncMock(
        return_value=[(3, "popular duplicate"), (5, "popular target"), (1, "owned")]
    )
    monkeypatch.setattr(retrieval, "get_user_recommendation_candidates", vector_search)
    monkeypatch.setattr(retrieval, "retrieve_popular", popularity)
    usable = {2: [1.0, 0.0], 3: [0.0, 1.0], 5: [0.6, 0.8]}
    load_vectors = AsyncMock(return_value=usable)
    monkeypatch.setattr(user_recommendation, "fetch_game_vectors", load_vectors)
    db, client = object(), object()
    seed = UserGameProfile(1, [0.0, 1.0], 600, "liked")

    pool = await retrieval.retrieve_candidates(
        db,
        client,
        [1.0, 0.0],
        [seed],
        frozenset({1}),
        retrieval.RetrievalConfig(profile_limit=12, seed_limit=8, popularity_limit=3),
    )

    assert [call.args for call in vector_search.await_args_list] == [
        (client, [1.0, 0.0], 12),
        (client, [0.0, 1.0], 8),
    ]
    popularity.assert_awaited_once_with(db, client, frozenset({1}), limit=3)
    load_vectors.assert_awaited_once_with(db, [2, 3, 4, 5])
    assert [row["steam_app_id"] for row in pool.scored] == [2, 3, 5]
    assert pool.scored[0]["name"] == "profile target"
    assert [row["score"] for row in pool.scored] == pytest.approx([1, 0, 0.6])
    counts = retrieval.candidate_diagnostics(
        pool, {2, 3, 5}, [2], frozenset({2, 5, 99}), {5}
    )
    assert counts["targets"]["both_vector_sources_eligible"] == 1
    assert counts["targets"]["popularity_only_eligible"] == 1
    assert counts["targets"]["absent_from_raw_sources"] == 1
    assert counts["targets"]["eligible_below_top20"] == 1
    assert counts["targets"]["top20"] == 1
    assert counts["counts"]["duplicates_removed"] == 3
    assert counts["counts"]["training_owned_removed"] == 1
    assert counts["counts"]["vector_removed"] == 1


@pytest.mark.asyncio
async def test_variants_pass_only_training_preferences_to_production_ranking(
    monkeypatch,
):
    training = [UserGameAffinityMetadata(7, 600, "liked", ["Action"], None)]
    profiles = [UserGameProfile(7, [1.0, 0.0], 600, "liked")]
    case = SimpleNamespace(
        training={"hybrid": (training, profiles), "content": (training, profiles)},
        split=HoldoutSplit(frozenset({7}), frozenset({42})),
    )
    monkeypatch.setattr(
        retrieval, "construct_profile_vector", lambda games: games[0].vector
    )
    monkeypatch.setattr(
        retrieval,
        "select_representative_seed_games",
        lambda games, count: games[:count],
    )
    items = [item(42), item(55)]
    fake_pool = retrieval.CandidatePool(items, [], [], items, items, items, {})
    get_pool = AsyncMock(return_value=fake_pool)
    monkeypatch.setattr(retrieval, "retrieve_candidates", get_pool)
    mock_scoring = AsyncMock()

    async def rank(db, candidates, *, load_affinity_metadata, as_of):
        await mock_scoring(await load_affinity_metadata())
        return [SimpleNamespace(steam_app_id=42, name="Held-out")]

    monkeypatch.setattr(retrieval, "rank_recommendation_candidates", rank)
    config = retrieval.RetrievalConfig()
    row, _ = await retrieval.run_variant(
        object(), object(), case, config, date(2026, 11, 20), set()
    )
    assert row["metrics"]["recall_at_10"] == 1
    assert row["coverage"] == 1
    assert get_pool.await_args.args[3] == profiles
    assert get_pool.await_args.args[4] == frozenset({7})
    mock_scoring.assert_awaited_once_with(training)
    assert row["funnel"]["targets"]["removed_for_metadata_or_reviews"] == 0


@pytest.mark.asyncio
async def test_content_applies_same_review_floor_before_budget_metrics(monkeypatch):
    items = [item(9), item(10), item(11)]
    fake_pool = retrieval.CandidatePool(items, [], [], items, items, items, {})
    case = SimpleNamespace(
        training={"content": ([], [])},
        split=HoldoutSplit(frozenset({1}), frozenset({9, 10, 11})),
    )
    monkeypatch.setattr(
        retrieval, "construct_profile_vector", lambda profiles: [1.0, 0.0]
    )
    monkeypatch.setattr(
        retrieval, "retrieve_candidates", AsyncMock(return_value=fake_pool)
    )
    monkeypatch.setattr(
        retrieval,
        "get_candidate_ranking_metadata",
        AsyncMock(
            return_value={
                9: CandidateRankingMetadata(9, 499, 300, 199, None, None),
                10: CandidateRankingMetadata(10, 500, 400, 100, None, None),
            }
        ),
    )
    row, _ = await retrieval.run_variant(
        object(),
        object(),
        case,
        retrieval.RetrievalConfig(seeds=0),
        date(2026, 11, 20),
        set(),
        content=True,
    )
    assert row["candidate_recall"]["100"] == pytest.approx(1 / 3)
    assert row["funnel"]["targets"]["removed_for_metadata_or_reviews"] == 2


def result(
    *, ndcg=0.04, coverage=0.3, median=100, p95=120, popularity=0.1, inter_user=0.2
):
    return {
        "metrics": {"ndcg_at_10": ndcg, "recall_at_20": 0.12},
        "coverage": coverage,
        "latency": {"total_ms": {"median_ms": median, "p95_ms": p95}},
        "top10_jaccard_with_popularity": popularity,
        "mean_inter_user_top10_jaccard": inter_user,
    }


def test_selection_and_final_decision_are_frozen_by_development_and_paired_evidence():
    aggregates = {
        runner.BASELINE: result(),
        "wider_profile": result(ndcg=0.06, coverage=0.4, p95=160),
        "deeper_seeds": result(ndcg=0.06, coverage=0.4, inter_user=0.3),
        "popularity_supplement": result(ndcg=0.065, coverage=0.4),
        runner.COMBINED: result(ndcg=0.066, coverage=0.4),
    }
    selected, gates = runner.select_variant(aggregates)
    assert selected == "popularity_supplement"
    assert not gates["wider_profile"]["p95"]
    assert not gates["deeper_seeds"]["inter_user_overlap"]
    assert not gates[runner.COMBINED]["stronger_than_constituents"]
    test = {
        "strategies": aggregates,
        "paired_vs_original": {
            selected: {
                "ndcg_at_10": {"ci95": [-0.01, 0.02]},
                "coverage": {"ci95": [0.05, 0.10]},
            }
        },
    }
    assert not runner.production_checks(test, selected)["enable"]
    test["paired_vs_original"][selected]["ndcg_at_10"]["ci95"][0] = 0.005
    assert runner.production_checks(test, selected)["enable"]
    assert not runner.production_checks(test, None)["enable"]


@pytest.mark.asyncio
async def test_original_instrumented_candidate_pool_matches_production(monkeypatch):
    original = retrieval.RetrievalConfig()
    seeds = [UserGameProfile(1, [0.0, 1.0], 300, None)]
    vector = [1.0, 0.0]
    owned = frozenset({1, 3})
    db, client = object(), object()
    search = AsyncMock(
        side_effect=lambda _client, _vector, candidate_k: (
            [item(3), item(20), item(40)]
            if candidate_k == original.profile_limit
            else [item(20), item(60), item(1)]
        )
    )
    for module in (retrieval, user_recommendation):
        monkeypatch.setattr(module, "get_user_recommendation_candidates", search)
    monkeypatch.setattr(
        user_recommendation,
        "fetch_game_vectors",
        AsyncMock(return_value={20: [0.9, 0.1], 60: [0.1, 0.9]}),
    )
    popular = AsyncMock(
        side_effect=AssertionError("Original hybrid has no popularity branch")
    )
    monkeypatch.setattr(retrieval, "retrieve_popular", popular)

    measured = await retrieval.retrieve_candidates(
        db, client, vector, seeds, owned, original
    )
    production = await user_recommendation.get_multi_source_recommendation_candidates(
        db,
        client,
        "",
        vector,
        set(owned),
        profile_candidate_k=original.profile_limit,
        seed_candidate_k=original.seed_limit,
        seed_games=seeds,
    )

    assert measured.scored == production.candidates
    assert len(measured.merged) == production.merged_count
    assert len(measured.unowned) == production.after_owned_count
    popular.assert_not_awaited()

"""Synthetic fixtures for the Phase A search-quality benchmark."""

import json
import sys
from math import log2
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gamerec.scripts import evaluate_search_quality as benchmark
from gamerec.services.hybrid_search import HybridSearchResult, RankedSearchGame


def test_ranking_metrics_use_sparse_grades_and_exact_targets():
    # A duplicate occupies one position. Unjudged and grade-0 games earn zero.
    case = benchmark.SearchCase("Known title", "title", {1: 3, 3: 2, 4: 1}, 1)
    scores = benchmark.score_ranking(case, [8, 8, 3, 1, 7])
    assert scores["recall_at_20"] == 1.0
    assert scores["mrr_at_10"] == pytest.approx(1 / 3)
    assert scores["ndcg_at_10"] == pytest.approx(
        (3 / log2(3) + 7 / log2(4)) / (7 + 3 / log2(3) + 1 / log2(4))
    )


def test_absent_targets_and_undefined_metrics_are_distinct():
    case = benchmark.SearchCase("Not found", "title", {5: 3}, 5)
    assert benchmark.score_ranking(case, list(range(20, 43))) == {
        "recall_at_20": 0,
        "ndcg_at_10": 0,
        "mrr_at_10": 0,
    }
    case = benchmark.SearchCase("Unlabelled positives", "other", {7: 0})
    assert all(value is None for value in benchmark.score_ranking(case, [7]).values())


@pytest.mark.parametrize(
    "row",
    [
        {"query": "  ", "category": "other", "labels": {"1": 3}},
        {"query": "fps", "category": "term", "labels": {"1": 4}},
        {"query": "fps", "category": "term", "labels": {"1": True}},
        {"query": "fps", "category": "term", "labels": {"01": 3}},
        {"query": "title", "category": "title", "labels": {"1": 3}, "exact_app_id": 2},
    ],
)
def test_invalid_dataset_rows_are_rejected(row):
    with pytest.raises(ValueError):
        benchmark.parse_dataset(json.dumps([row]).encode())


@pytest.mark.asyncio
async def test_baseline_benchmark_exports_original_results_and_counts(monkeypatch):
    cases = benchmark.parse_dataset(
        b'[{"query":" fps ","category":"term","labels":{"2":2,"3":3,"4":3}}]'
    )
    ranked = RankedSearchGame(2, "Returned", 0.8, 0.6, 0.75, 0.76)
    hybrid = AsyncMock(
        return_value=HybridSearchResult(
            [
                {"steam_app_id": 3, "name": "Filtered", "score": 0.9},
                {"steam_app_id": 2, "name": "Returned", "score": 0.8},
            ],
            1,
            frozenset({2}),
            frozenset(),
            [ranked],
            1,
        )
    )
    embed = AsyncMock(return_value=[0.1])
    monkeypatch.setattr(benchmark, "get_query_embedding", embed)
    monkeypatch.setattr(benchmark, "hybrid_search_games", hybrid)
    db, qdrant = object(), object()
    report = await benchmark.evaluate(
        db, qdrant, cases, "baseline", warmups=1, repeats=2
    )

    assert [call.args for call in embed.await_args_list] == [("fps",)] * 3
    assert hybrid.await_args.args == (db, qdrant, [0.1])
    assert hybrid.await_args.kwargs["candidate_k"] == 1000
    assert hybrid.await_args.kwargs["min_total_reviews"] == 100
    row = report["queries"][0]
    assert [item["raw_rank"] for item in row["judgments"]] == [2, 1, None]
    assert [item["final_rank"] for item in row["judgments"]] == [1, None, None]
    assert [item["eligible"] for item in row["judgments"]] == [True, False, False]
    assert row["raw_candidates"][0]["score"] == 0.9
    assert row["games"][0]["heuristic_grade"] == 2
    assert row["latency_ms"]["count"] == 2
    assert report["aggregate"]["macro_metrics"]["recall_at_20"] == pytest.approx(1 / 3)
    assert report["aggregate"]["metric_query_counts"]["mrr_at_10"] == 0
    assert report["by_category"]["term"] == report["aggregate"]


@pytest.mark.asyncio
async def test_expanded_benchmark_uses_production_query_preparation(monkeypatch):
    prepared = AsyncMock(return_value="competitive first-person shooter")
    monkeypatch.setitem(
        sys.modules,
        "gamerec.services.search_query",
        SimpleNamespace(prepare_search_query=prepared),
    )
    embed = AsyncMock(return_value=[0.1])
    result = HybridSearchResult([], 0, frozenset(), frozenset(), [])
    hybrid = AsyncMock(return_value=result)
    monkeypatch.setattr(benchmark, "get_query_embedding", embed)
    monkeypatch.setattr(benchmark, "hybrid_search_games", hybrid)
    db, qdrant = object(), object()
    case = benchmark.SearchCase("competitive fps", "term", {1: 3})
    processed, returned, timings = await benchmark.run_once(
        db, qdrant, case, "expanded"
    )

    prepared.assert_awaited_once_with(db, case.query)
    embed.assert_awaited_once_with(processed)
    assert processed == "competitive first-person shooter"
    assert returned is result
    assert set(timings) == set(benchmark.STAGES)
    assert timings["total_ms"] >= max(timings.values())

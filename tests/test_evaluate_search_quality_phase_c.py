"""Regression checks for the three-method Phase C evaluator."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gamerec.scripts import evaluate_search_quality_phase_b as phase_b
from gamerec.scripts import evaluate_search_quality_phase_c as phase_c
from gamerec.scripts.evaluate_search_quality import DEFAULT_DATASET, STAGES, SearchCase
from gamerec.services import query_aware_search
from gamerec.services.hybrid_search import RankedSearchGame
from gamerec.services.search_filters import SearchFilters


def test_phase_c_supplement_preserves_base_and_covers_required_intents():
    cases = phase_c.combined_cases(
        DEFAULT_DATASET.read_bytes(), phase_c.DEFAULT_SUPPLEMENT.read_bytes()
    )
    assert len(cases) == 47
    assert phase_c.DIAGNOSTIC_QUERIES <= {case.query for case in cases}
    assert {
        case.query: case.exact_app_id for case in cases if case.category == "near_title"
    } == {"Counter Strike 2": 730, "Monster Hunter World": 582010}
    assert {case.query for case in cases if case.category == "metadata"} == {
        "co-op",
        "multiplayer",
        "strategy",
        "simulation",
    }
    supplement = json.dumps(
        [{"query": "FPS", "category": "terminology", "labels": {"730": 3}}]
    ).encode()
    with pytest.raises(ValueError, match="overlaps"):
        phase_c.combined_cases(DEFAULT_DATASET.read_bytes(), supplement)


@pytest.mark.asyncio
async def test_query_aware_evidence_keeps_channel_ranks_and_human_grades_separate(
    monkeypatch,
):
    case = SearchCase("story driven shooter", "descriptive", {730: 3, 220: 3, 42: 2})
    result = SimpleNamespace(
        semantic_candidates=[{"steam_app_id": 730, "name": "Shooter", "score": 0.7}],
        lexical_candidates=[{"steam_app_id": 730, "name": "Shooter", "score": 0.6}],
        title_candidates=[],
        metadata_candidates=[{"steam_app_id": 42, "name": "Other", "score": 0.0}],
        eligible_ids={730, 42},
        ranked=[RankedSearchGame(730, "Shooter", 0.7, 0.3, 0.5, 0.6)],
        route="descriptive",
        processed_query=case.query,
        timings={**dict.fromkeys(STAGES, 2.0), "semantic_ms": 0.5, "title_ms": 0},
    )
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(query_aware_search, "query_aware_search_games", run)

    evidence, timings = await phase_c.measure(
        None, None, case, "query_aware", {730: 0, 220: 3}
    )

    run.assert_awaited_once_with(
        None, None, case.query, top_k=20, filters=SearchFilters()
    )
    assert evidence["retrieval"]["union_count"] == 2
    assert evidence["retrieval"]["metadata_count"] == 1
    assert evidence["retrieval"]["eligible_labelled_coverage"] == pytest.approx(2 / 3)
    assert evidence["labelled_candidates"]["42"]["metadata_rank"] == 1
    assert evidence["fps_examples"]["730"]["semantic_rank"] == 1
    assert evidence["games"][0]["heuristic_grade"] == 3
    assert evidence["games"][0]["human_grade"] == 0
    assert evidence["human_metrics"]["recall_at_20"] == 0
    assert evidence["route"] == "descriptive"
    evidence.update(
        query=case.query, category=case.category, exact_app_id=None, timings=[timings]
    )
    summary = phase_c.describe_method([evidence])
    assert summary["by_route"]["descriptive"]["queries"] == 1
    assert summary["aggregate"]["latency_ms"]["semantic_ms"]["median_ms"] == 0.5
    assert "title_ms" not in summary["aggregate"]["latency_ms"]


@pytest.mark.asyncio
async def test_rotation_and_review_pool_include_query_aware_results():
    cases = [SearchCase("co-op survival", "descriptive", {730: 3})]
    calls = []

    async def measurement(db, client, case, method, labels):
        calls.append(method)
        app_id = {"vector": 10, "hybrid": 20, "query_aware": 30}[method]
        return {"games": [{"steam_app_id": app_id, "name": "One game"}]}, {
            "total_ms": 1
        }

    results = await phase_b.evaluate(
        None,
        None,
        cases,
        warmups=1,
        repeats=1,
        human_labels={},
        methods=phase_c.METHODS,
        measure_method=measurement,
    )

    assert calls == [
        "vector",
        "hybrid",
        "query_aware",
        "hybrid",
        "query_aware",
        "vector",
    ]
    assert {
        app_id
        for _, app_id, _ in phase_b.pooled_results(results, phase_c.DIAGNOSTIC_QUERIES)
    } == {10, 20, 30}
    assert all(len(rows[0]["timings"]) == 1 for rows in results.values())

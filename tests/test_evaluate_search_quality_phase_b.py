from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gamerec.scripts import evaluate_search_quality_phase_b as benchmark
from gamerec.scripts.evaluate_search_quality import STAGES, SearchCase
from gamerec.services.hybrid_search import RankedSearchGame


def _ranked(app_id: int) -> RankedSearchGame:
    return RankedSearchGame(app_id, f"Game {app_id}", 0.0, 0.1, 0.2, 0.3)


def _candidate(app_id: int, score: float) -> dict:
    return {"steam_app_id": app_id, "name": f"Game {app_id}", "score": score}


def _row(
    case: SearchCase, candidate_ids: list[int], result_ids: list[int], time_ms: int
) -> dict:
    details = benchmark.evidence_details(
        case,
        semantic=[_candidate(app_id, 0.5) for app_id in candidate_ids],
        lexical=[],
        eligible_ids=candidate_ids,
        ranked=[_ranked(app_id) for app_id in result_ids],
        human_grades={},
    )
    return {
        **details,
        "query": case.query,
        "category": case.category,
        "exact_app_id": case.exact_app_id,
        "timings": [{stage: time_ms for stage in STAGES}],
    }


def test_ranks_distinguish_raw_eligible_and_final_stages():
    case = SearchCase("fps", "terminology", {730: 3, 100: 2, 200: 2})
    row = benchmark.evidence_details(
        case,
        semantic=[_candidate(730, 0.8), _candidate(100, 0.4)],
        lexical=[_candidate(100, 50.0), _candidate(200, 30.0)],
        eligible_ids=[100, 200],
        ranked=[_ranked(200)],
        human_grades={200: 1},
    )
    assert row["retrieval"]["union_count"] == 3
    assert row["retrieval"]["raw_labelled_coverage"] == 1
    assert row["retrieval"]["eligible_labelled_coverage"] == pytest.approx(2 / 3)
    assert row["metrics"]["recall_at_20"] == pytest.approx(1 / 3)
    assert row["labelled_candidates"]["100"]["lexical_score"] == 50.0
    assert row["fps_examples"]["730"] == {
        "semantic_rank": 1,
        "semantic_score": 0.8,
        "lexical_rank": None,
        "lexical_score": None,
        "retrieved": True,
        "eligible": False,
        "final_rank": None,
    }
    assert row["games"][0]["heuristic_grade"] == 2
    assert row["games"][0]["human_grade"] == 1
    assert row["human_metrics"]["recall_at_20"] is None


@pytest.mark.asyncio
async def test_method_order_rotates_and_warmups_are_not_measured(monkeypatch):
    calls = []
    cases = [SearchCase("fps", "terminology", {123: 3})]

    async def measure(db, client, case, method, grades):
        calls.append((case.query, method, grades))
        return {"query": case.query}, {stage: len(calls) for stage in STAGES}

    monkeypatch.setattr(benchmark, "measure", measure)
    rows = await benchmark.evaluate(
        None, None, cases, warmups=1, repeats=2, human_labels={"fps": {123: 3}}
    )
    assert [call[1] for call in calls] == [
        "vector",
        "lexical",
        "hybrid",
        "lexical",
        "hybrid",
        "vector",
        "hybrid",
        "vector",
        "lexical",
    ]
    assert all(call[2] == {123: 3} for call in calls)
    assert [timing["total_ms"] for timing in rows["hybrid"][0]["timings"]] == [5, 7]


def test_quantitative_gate_needs_quality_coverage_exact_titles_and_p95():
    fps = SearchCase("fps", "terminology", {730: 3})
    exact = SearchCase("Exact", "title", {100: 3}, 100)
    vector = [_row(fps, [10], [10], 80), _row(exact, [100], [100], 80)]
    hybrid = [_row(fps, [730], [730], 100), _row(exact, [100], [100], 100)]
    gate = benchmark.quantitative_gate({"vector": vector, "hybrid": hybrid})
    assert gate["passes_quantitative_gate"]
    assert gate["default_rollout"] == "Pending human review"
    hybrid[1] = _row(exact, [100, 101], [101, 100], 101)
    failing_gate = benchmark.quantitative_gate({"vector": vector, "hybrid": hybrid})
    assert not failing_gate["passes_quantitative_gate"]
    assert not failing_gate["checks"]["exact_title_ranks_preserved"]
    assert not failing_gate["checks"]["p95_within_25_percent"]


def test_human_csv_keeps_blank_rows_unjudged_and_accepts_explicit_zero(tmp_path):
    path = tmp_path / "ratings.csv"
    data = "query,steam_app_id,human_grade\nfps,730,\nfps,220,0\nfps,10,3\n"
    path.write_text(data)
    cases = [SearchCase("fps", "terminology", {730: 3})]
    assert benchmark.load_human_judgments(path, cases) == {"fps": {220: 0, 10: 3}}
    path.write_text(data + "fps,10,2\n")
    with pytest.raises(ValueError, match="Duplicate"):
        benchmark.load_human_judgments(path, cases)
    path.write_text(data + "fps,14,4\n")
    with pytest.raises(ValueError, match="Invalid"):
        benchmark.load_human_judgments(path, cases)


@pytest.mark.asyncio
async def test_review_pool_deduplicates_and_exports_no_source_order():
    case = SearchCase("fps", "terminology", {730: 3})
    other = SearchCase("Exact", "title", {19: 3}, 19)
    results = {
        method: [_row(case, ids, ids, 80), _row(other, [19], [19], 80)]
        for method, ids in zip(
            benchmark.METHODS, ([730], [1, 730], [730, 2]), strict=True
        )
    }
    pool = benchmark.pooled_results(results)
    assert [app_id for _, app_id, _ in pool] == [1, 2, 730]
    db = AsyncMock()
    db.execute.return_value = [
        SimpleNamespace(
            steam_app_id=730,
            short_description="=1+2",
            genres=["Action", 1],
            categories=["PvP"],
        ),
    ]
    rows = await benchmark.review_rows(db, pool, {"fps": {1: 0}})
    assert [row["human_grade"] for row in rows] == [0, "", ""]
    assert rows[-1]["description"] == "'=1+2"
    assert rows[-1]["genres"] == "Action"
    assert set(rows[0]) == set(benchmark.REVIEW_FIELDS)

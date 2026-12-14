"""Bounded, privacy-safe administrative explanation evaluation."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

from gamerec.schemas.recommendation_explanation import (
    ExplanationGame,
    RecommendationExplanationContext,
    RecommendationExplanationResponse,
    RecommendationSignals,
)
from gamerec.scripts import evaluate_recommendation_explanations as script
from gamerec.services.hybrid_user_recommendation import RankedCandidate

IDENTITY = "76561198000000001"


def candidate(appid, **kwargs):
    return RankedCandidate(
        steam_app_id=appid,
        name=f"Game {appid}",
        similarity_score=kwargs.get("similarity", 0.1),
        popularity_score=kwargs.get("popularity", 0.1),
        review_quality=0.8,
        hybrid_score=0.5,
        affinity_score=kwargs.get("affinity", 0.1),
        recency_score=kwargs.get("recency", 0.1),
    )


def context(appid):
    return RecommendationExplanationContext(
        target=ExplanationGame(steam_app_id=appid, name="Stored game", genres=["RPG"]),
        recommendation_signals=RecommendationSignals.model_validate(candidate(appid)),
    )


def output(appid):
    return RecommendationExplanationResponse(
        steam_app_id=appid,
        game_name="Stored game",
        explanation="A general role-playing adventure.",
        matching_features=["RPG"],
        related_games=[],
    )


def test_selection_uses_distinct_relative_extrema_and_stable_appid_ties():
    games = [
        candidate(5),
        candidate(4, recency=1),
        candidate(3, popularity=1),
        candidate(2, affinity=1),
        candidate(1, similarity=1),
        candidate(6),
    ]
    selected = script.select_cases(games)
    assert [appid for _, appid in selected] == [1, 2, 3, 4, 5]
    assert script.select_cases(list(reversed(games))) == selected
    assert script.select_cases([]) == []


@pytest.mark.parametrize("value", ["", "0", "1,1", "1,-2", "1,2,3,4,5,6", "1,x"])
def test_appids_are_bounded_positive_unique_public_identifiers(value):
    with pytest.raises(script.argparse.ArgumentTypeError):
        script.parse_app_ids(value)
    assert script.parse_app_ids(" 10,20 ") == [10, 20]


@pytest.mark.asyncio
async def test_evaluation_records_context_timings_safe_errors_and_pending_reviews(
    monkeypatch,
):
    db, client = AsyncMock(), Mock()
    ranker = AsyncMock(return_value=[candidate(1), candidate(2), candidate(3)])
    reader = AsyncMock(side_effect=[context(1), None, RuntimeError(IDENTITY)])
    generator = AsyncMock(return_value=output(1))
    monkeypatch.setattr(script, "get_user_recommendations", ranker)
    monkeypatch.setattr(script, "get_recommendation_explanation_context", reader)
    monkeypatch.setattr(script, "generate_recommendation_explanation", generator)
    report = await script.evaluate(db, client, IDENTITY, [1, 2, 3])
    ranker.assert_awaited_once_with(db, IDENTITY, limit=100)
    assert [call.args for call in reader.await_args_list] == [
        (db, IDENTITY, appid) for appid in [1, 2, 3]
    ]
    generator.assert_awaited_once()
    db.rollback.assert_awaited_once()
    assert report["error_count"] == 2
    assert report["cases"][1]["error"] == "RecommendationUnavailable"
    assert report["cases"][2]["error"] == "RuntimeError"
    assert all(case["manual_review"] is None for case in report["cases"])
    assert report["cases"][0]["generation_ms"] >= 0
    assert (
        report["cases"][0]["context"]["recommendation_signals"]["hybrid_score"] == 0.5
    )
    assert report["generation_latency_ms"]["count"] == 1
    assert IDENTITY not in json.dumps(report, allow_nan=False)
    markdown = script.render_markdown(report)
    assert "Human quality ratings remain pending" in markdown
    assert IDENTITY not in markdown


@pytest.mark.asyncio
async def test_empty_recommendations_report_missing_cases_without_inference(
    monkeypatch,
):
    monkeypatch.setattr(script, "get_user_recommendations", AsyncMock(return_value=[]))
    generator = AsyncMock()
    monkeypatch.setattr(script, "generate_recommendation_explanation", generator)
    report = await script.evaluate(AsyncMock(), Mock(), IDENTITY)
    assert report["cases"] == []
    assert report["missing_case_count"] == 5
    generator.assert_not_awaited()


@pytest.mark.asyncio
async def test_invalid_private_configuration_makes_no_requests(monkeypatch):
    ranker = AsyncMock()
    monkeypatch.setattr(script, "get_user_recommendations", ranker)
    with pytest.raises(ValueError):
        await script.evaluate(AsyncMock(), Mock(), "invalid")
    ranker.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, True])
async def test_main_closes_resources_and_suppresses_private_failure_details(
    monkeypatch, tmp_path, capsys, failure
):
    db, client = AsyncMock(), AsyncMock()
    db.__aenter__.return_value = db
    client.__aenter__.return_value = client
    report = {
        "mode": "administrative read-only",
        "selection_note": "Relative selection",
        "latency_note": "Single samples",
        "attribution_note": "Descriptive similarity",
        "cases": [],
        "error_count": 0,
    }
    evaluator = AsyncMock(return_value=report)
    if failure:
        evaluator.side_effect = RuntimeError(IDENTITY)
    dispose = AsyncMock()
    monkeypatch.setattr(script, "SessionLocal", lambda: db)
    monkeypatch.setattr(script, "create_ollama_client", lambda: client)
    monkeypatch.setattr(script, "evaluate", evaluator)
    monkeypatch.setattr(script, "engine", Mock(dispose=dispose))
    if failure:
        with pytest.raises(SystemExit):
            await script.main(["--output-dir", str(tmp_path)])
    else:
        await script.main(["--output-dir", str(tmp_path)])
        assert len(list(tmp_path.glob("personalised_*.json"))) == 1
        assert len(list(tmp_path.glob("personalised_*.md"))) == 1
    db.__aexit__.assert_awaited_once()
    client.__aexit__.assert_awaited_once()
    dispose.assert_awaited_once()
    assert IDENTITY not in capsys.readouterr().out

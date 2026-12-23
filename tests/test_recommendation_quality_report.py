import json
from datetime import UTC, datetime

from gamerec.services.recommendation_quality_report import (
    render_quality_report,
    write_quality_report,
)


def test_artifacts_allowlist_aggregate_fields_and_public_titles(tmp_path):
    # A synthetic identifier and history record exercise the reporting boundary.
    private_id = "76561190000000000"
    result = {
        "configuration": {
            "seed": 42,
            "model_name": "Fixture model",
            "environment": {
                "python": "3.13",
                "host": private_id,
            },
            "steamid64": private_id,
        },
        "audit": {"users": 1, "evaluated_users": 1, "holdout_targets": 2},
        "strategies": {
            "hybrid": {
                "metrics": {"ndcg_at_10": 0.25, "private_per_user": [private_id]},
                "retrieval_coverage": 0.5,
                "timings": {
                    "first": {"total_ms": {"count": 1, "median_ms": 80.0}},
                    "warm": {
                        "total_ms": {"count": 3, "median_ms": 40.0, "p95_ms": 50.0}
                    },
                },
            },
            "popularity": {"metrics": {"ndcg_at_10": 0.5}},
            "hybrid_without_preferences": {"metrics": {"ndcg_at_10": 0.12}},
        },
        "cases": [
            {
                "case": private_id,
                "holdout_ids": [12345],
                "recommendations": {
                    "hybrid": [
                        {
                            "steam_app_id": 20,
                            "name": f"Fixture | {private_id}",
                            "affinity_score": 0.5,
                            "playtime_minutes": 999,
                        }
                    ],
                },
            }
        ],
        "skipped": {"insufficient_eligible_positives": 1, private_id: 4},
        "raw_library": {"steamid64": private_id, "steam_app_id": 12345},
        "shared_setup_ms": 40.0,
    }
    report, raw = write_quality_report(
        result, tmp_path, now=datetime(2026, 11, 19, 1, 2, 3, tzinfo=UTC)
    )
    assert report.parent.name == "quality_20261119T010203000000Z"
    assert report.parent == raw.parent
    markdown = report.read_text(encoding="utf-8")
    payload = raw.read_text(encoding="utf-8")
    assert markdown == render_quality_report(result)
    for value in (private_id, "12345", "raw_library", "private_per_user"):
        assert value not in markdown
        assert value not in payload
    data = json.loads(payload)
    assert data["audit"]["holdout_targets"] == 2
    assert data["strategies"]["hybrid"]["timings"]["warm"]["total_ms"]["count"] == 3
    assert data["cases"][0]["case"] == "Case 1"
    assert data["cases"][0]["recommendations"]["hybrid"][0] == {
        "steam_app_id": 20,
        "name": "Fixture | [redacted]",
        "affinity_score": 0.5,
    }
    assert "Fixture \\|" in markdown
    assert "**Popularity** (0.500)" in markdown
    assert "**+0.130 nDCG@10**" in markdown


def test_empty_dataset_reports_unavailable_metrics_and_examples(tmp_path):
    result = {
        "audit": {"users": 0, "evaluated_users": 0},
        "strategies": {"content": {"metrics": {"recall_at_5": None}}},
    }
    report, raw = write_quality_report(result, tmp_path)
    assert json.loads(raw.read_text(encoding="utf-8"))["strategies"]["content"][
        "metrics"
    ] == {"recall_at_5": None}
    markdown = report.read_text(encoding="utf-8")
    assert "No paired ranking metrics were available." in markdown
    assert "No real evaluation cases were available." in markdown

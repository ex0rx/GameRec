import csv
import json
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gamerec.core.config import settings
from gamerec.scripts import evaluate_recommendation_quality as phase6
from gamerec.scripts import evaluate_steam200k as evaluator
from gamerec.services import personalised_recommendation, user_recommendation
from gamerec.services.hybrid_user_recommendation import CandidateRankingMetadata
from gamerec.services.steam200k import (
    Dataset,
    Interaction,
    TitleMatch,
    map_history,
    match_titles,
    read_dataset,
)


def test_csv_purchase_play_conversion_and_duplicates(tmp_path):
    source = tmp_path / "steam-200k.csv"
    with source.open("w", encoding="utf-8", newline="") as output:
        csv.writer(output).writerows(
            [
                ("1", "A, quoted game", "purchase", "1", "0"),
                ("1", "A, quoted game", "purchase", "1.0", "0"),
                ("1", "A, quoted game", "play", "5.125", "0"),
                ("1", "A, quoted game", "play", "5.125", "0"),
                ("1", "A, quoted game", "play", "1", "0"),
                ("2", "A, quoted game", "play", "1.5", "0"),
                ("2", "Purchase only", "purchase", "1", "0"),
                ("2", "Broken", "play", "NaN", "0"),
                ("2", "", "play", "1", "0"),
                ("2", "Too short"),
            ]
        )

    data = read_dataset(source)
    assert data.histories == {
        "1": {"A, quoted game": Interaction(True, 308)},
        "2": {
            "A, quoted game": Interaction(False, 90),
            "Purchase only": Interaction(True),
        },
    }
    assert data.audit["row_counts"] == {
        "rows": 10,
        "purchase": 3,
        "play": 4,
        "invalid_shape": 1,
        "missing_required_field": 1,
        "invalid_identity_or_event": 0,
        "invalid_value": 1,
        "repeated_event": 3,
        "exact_duplicate": 2,
    }
    assert data.audit["playtime_minutes"]["median"] == 199
    assert data.audit["library_sizes"]["median"] == 1.5
    assert data.audit["user_title_interactions"] == 3


def test_empty_or_wrong_format_rejected(tmp_path):
    source = tmp_path / "other.csv"
    source.write_text("user;title;event;value\n", encoding="utf-8")
    with pytest.raises(ValueError, match="No usable interactions"):
        read_dataset(source)


def test_titles_prefer_exact_and_exclude_ambiguous_names():
    titles = ["GALAXY-QUEST", "Galaxy Quest™", "Double", "Space: Race", "C++", "Lost"]
    matches = match_titles(
        titles,
        [
            (1, "Galaxy-Quest"),
            (2, "Galaxy Quest"),
            (3, "Double"),
            (4, "DOUBLE"),
            (6, "Space — Race"),
            (9, "C"),
        ],
    )
    assert matches == {
        "GALAXY-QUEST": TitleMatch("exact", (1,)),
        "Galaxy Quest™": TitleMatch("ambiguous", (1, 2)),
        "Double": TitleMatch("ambiguous", (3, 4)),
        "Space: Race": TitleMatch("normalized", (6,)),
        "C++": TitleMatch("unmatched"),
        "Lost": TitleMatch("unmatched"),
    }


def test_aliases_merge_without_adding_playtime_and_mapping_checks_csv_provenance(
    tmp_path,
):
    history = {
        "Exact": Interaction(purchased=True, minutes=300),
        "Alias": Interaction(minutes=400),
        "Ambiguous": Interaction(minutes=2000),
    }
    matches = {
        "Exact": TitleMatch("exact", (10,)),
        "Alias": TitleMatch("normalized", (10,)),
        "Ambiguous": TitleMatch("ambiguous", (11, 12)),
    }
    data = Dataset({"1": history}, Counter(history.keys()), {}, "hash-a")
    path = tmp_path / "title_mapping.json"
    path.write_text(
        json.dumps(evaluator.mapping_document(data, matches)), encoding="utf-8"
    )
    assert evaluator.load_mapping(path, data) == matches
    assert map_history(history, matches) == {10: Interaction(True, 400)}
    with pytest.raises(ValueError, match="does not match"):
        evaluator.load_mapping(path, Dataset({}, data.title_rows, {}, "hash-b"))


def synthetic_data():
    vectors = {
        app_id: [1.0, *([0.0] * (settings.embeddings_vector_size - 1))]
        for app_id in range(1, 14)
    }
    meta = {
        app_id: CandidateRankingMetadata(app_id, 1000, 800, 200, ["Action"], ["Co-op"])
        for app_id in vectors
    }
    matches = {f"Game {app_id}": TitleMatch("exact", (app_id,)) for app_id in meta}
    histories = {
        "987654321": {
            f"Game {app_id}": Interaction(True, app_id * 400) for app_id in range(1, 6)
        },
        "987654322": {
            f"Game {app_id}": Interaction(True, app_id * 400) for app_id in range(6, 11)
        },
        "987654323": {
            f"Game {app_id}": Interaction(True, 400) for app_id in range(9, 14)
        },
    }
    histories["987654321"]["Game 13"] = Interaction(True)
    catalogue = evaluator.Catalogue(meta, vectors, set(vectors), set(range(1, 13)))
    return Dataset(histories, Counter(matches.keys()), {}, "hash"), matches, catalogue


def test_audit_and_split_exclude_ineligible_targets_and_remove_all_holdout_evidence():
    data, matches, catalogue = synthetic_data()
    args = evaluator.parse_args([])
    audit, cases = evaluator.audit_and_prepare(data, matches, catalogue, args)
    _, repeated = evaluator.audit_and_prepare(data, matches, catalogue, args)

    assert cases == repeated
    assert audit["eligibility_by_minimum_positives"][5] == {
        "source": 3,
        "mapped": 3,
        "common_catalogue": 2,
    }
    assert audit["eligible_users"] == 2
    assert audit["skipped"] == {"insufficient_eligible_positives": 1}
    for case, games in zip(cases, (set(range(1, 6)), set(range(6, 11))), strict=True):
        assert len(case.split.target_ids) == 1
        assert case.split.target_ids <= games
        assert case.split.target_ids.isdisjoint(case.split.training_owned_ids)
        assert {
            item.steam_app_id for item in case.training["content"][0]
        } == games - case.split.target_ids
        for history, profiles in case.training.values():
            assert all(
                item.steam_app_id in case.split.training_owned_ids
                for item in [*history, *profiles]
            )
            assert all(item.preference is None for item in [*history, *profiles])
    assert 13 in cases[0].split.training_owned_ids
    assert 13 not in cases[1].split.training_owned_ids


@pytest.mark.asyncio
async def test_steam200k_calls_production_retrieval_and_ranking_with_isolated_users(
    monkeypatch,
):
    data, matches, catalogue = synthetic_data()
    args = evaluator.parse_args([])
    _, cases = evaluator.audit_and_prepare(data, matches, catalogue, args)
    db = object()
    qdrant = AsyncMock()
    qdrant.query_points.return_value = SimpleNamespace(
        points=[
            SimpleNamespace(id=app_id, score=1.0, payload={"name": f"Game {app_id}"})
            for app_id in catalogue.vectors
        ]
    )
    persisted_seeds = AsyncMock(side_effect=AssertionError("No application user reads"))
    monkeypatch.setattr(
        user_recommendation, "get_representative_seed_games", persisted_seeds
    )
    monkeypatch.setattr(
        user_recommendation,
        "fetch_game_vectors",
        AsyncMock(
            side_effect=lambda _db, ids: {
                app_id: catalogue.vectors[app_id] for app_id in ids
            }
        ),
    )
    load_meta = AsyncMock(
        side_effect=lambda _db, ids: {
            app_id: catalogue.metadata[app_id] for app_id in ids
        }
    )
    monkeypatch.setattr(phase6, "get_candidate_ranking_metadata", load_meta)
    monkeypatch.setattr(
        personalised_recommendation, "get_candidate_ranking_metadata", load_meta
    )
    monkeypatch.setattr(
        personalised_recommendation,
        "get_global_genre_statistics",
        AsyncMock(return_value=(1000, {"Action": 50})),
    )
    monkeypatch.setattr(
        personalised_recommendation,
        "get_total_max_reviews",
        AsyncMock(return_value=1000),
    )
    monkeypatch.setattr(phase6, "get_total_max_reviews", AsyncMock(return_value=1000))
    monkeypatch.setattr(
        phase6,
        "retrieve_popular",
        AsyncMock(
            side_effect=lambda _db, _client, owned: [
                (app_id, f"Game {app_id}") for app_id in catalogue.indexed - owned
            ]
        ),
    )

    result = await evaluator.evaluate_cases(db, qdrant, cases, args, date(2026, 11, 20))

    assert result["evaluated_users"] == 2
    assert result["held_out_targets"] == 2
    for strategy in result["strategies"].values():
        assert strategy["metrics"]["recall_at_20"] == 1.0
        assert strategy["candidate_coverage"] == 1.0
        assert strategy["latency"]["total_ms"]["count"] == 2
    persisted_seeds.assert_not_awaited()
    limits = [call.kwargs["limit"] for call in qdrant.query_points.await_args_list]
    assert limits.count(phase6.PROFILE_CANDIDATE_K) == 4
    assert limits.count(phase6.SEED_CANDIDATE_K) > 0
    assert all(user not in json.dumps(result) for user in data.histories)


@pytest.mark.asyncio
async def test_audit_only_opens_read_only_transaction_and_writes_local_artifacts(
    tmp_path, monkeypatch
):
    source = tmp_path / "steam-200k.csv"
    source.write_text("1,Test Game,play,6,0\n", encoding="utf-8")
    args = evaluator.parse_args(
        ["--csv", str(source), "--output-dir", str(tmp_path), "--audit-only"]
    )
    db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[None, SimpleNamespace(tuples=lambda: [(1, "Test Game")])]
        ),
        scalar=AsyncMock(return_value=1),
    )

    @asynccontextmanager
    async def session():
        yield db

    db.begin = session
    client = AsyncMock()
    client.count.return_value = SimpleNamespace(count=1)
    dispose = AsyncMock()
    monkeypatch.setattr(evaluator, "SessionLocal", session)
    monkeypatch.setattr(evaluator, "engine", SimpleNamespace(dispose=dispose))
    monkeypatch.setattr(evaluator, "get_qdrant_client", lambda: client)
    monkeypatch.setattr(
        evaluator,
        "load_catalogue",
        AsyncMock(return_value=evaluator.Catalogue({}, {}, {1}, set())),
    )
    evaluate = AsyncMock()
    monkeypatch.setattr(evaluator, "evaluate_cases", evaluate)

    await evaluator.main(args)

    sql_statements = [str(call.args[0]) for call in db.execute.await_args_list]
    assert (
        sql_statements[0]
        == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    )
    assert sql_statements[1].startswith("SELECT games.steam_app_id, games.name")
    evaluate.assert_not_awaited()
    client.close.assert_awaited_once()
    dispose.assert_awaited_once()
    result_path = next(tmp_path.glob("steam200k_*/results.json"))
    assert json.loads(result_path.read_text())["evaluation"] is None
    assert (
        "No ranking metrics measured." in result_path.with_name("report.md").read_text()
    )
    assert result_path.with_name("title_mapping.json").is_file()


@pytest.mark.asyncio
async def test_catalogue_checks_vector_presence_and_validity_in_both_backends(
    monkeypatch,
):
    dimensions = settings.embeddings_vector_size
    valid = [1.0] + [0.0] * (dimensions - 1)
    zero = [0.0] * dimensions
    vectors = AsyncMock(return_value={1: valid, 2: zero, 3: valid, 4: valid})
    monkeypatch.setattr(evaluator, "fetch_game_vectors", vectors)
    monkeypatch.setattr(
        evaluator, "get_candidate_ranking_metadata", AsyncMock(return_value={})
    )
    qdrant = AsyncMock()
    qdrant.retrieve.return_value = [
        SimpleNamespace(id=1, vector=valid),
        SimpleNamespace(id=2, vector=valid),
        SimpleNamespace(id=3, vector=None),
        SimpleNamespace(id=4, vector=zero),
    ]

    catalogue = await evaluator.load_catalogue(object(), qdrant, [1, 2, 3, 4, 5])

    assert catalogue.vectors.keys() == {1, 3, 4}
    assert catalogue.indexed == {1, 2, 3, 4}
    assert catalogue.usable_qdrant_vectors == {1, 2}
    assert qdrant.retrieve.await_args.kwargs["with_vectors"]

"""Exercise the bounded search backfill without inference or a live catalogue."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from gamerec.scripts import backfill_search_embeddings as backfill
from gamerec.scripts.audit_search_coverage import coverage_status
from gamerec.services.vector_sync import EmbeddingSyncRecord


@pytest.mark.parametrize(
    "app_ids", [[], [1, 1], [True], [0], [-3], [2**31], list(range(1, 22))]
)
def test_backfill_requires_at_most_twenty_distinct_positive_ids(app_ids):
    with pytest.raises(ValueError):
        backfill.validate_ids(app_ids)


@pytest.mark.parametrize(
    ("embedded", "indexed", "metadata", "description", "expected"),
    [
        (True, True, True, True, "indexed"),
        (True, False, True, True, "unsynced_vector"),
        (False, True, True, True, "orphan_point"),
        (False, False, False, False, "metadata_unavailable"),
        (False, False, None, False, "metadata_not_confirmed"),
        (False, False, True, False, "description_missing"),
        (False, False, True, True, "eligible_unembedded"),
    ],
)
def test_audit_classifies_missing_game_evidence(
    embedded, indexed, metadata, description, expected
):
    row = SimpleNamespace(
        steam_app_id=20,
        embedded=embedded,
        metadata_available=metadata,
        has_description=description,
    )
    assert coverage_status(row, {20} if indexed else set()) == expected


@pytest.mark.asyncio
async def test_target_preview_distinguishes_ineligible_and_resumable_games():
    def row(
        app_id, *, reviews=100, metadata=True, has_description=True, embedded=False
    ):
        return SimpleNamespace(
            steam_app_id=app_id,
            name=f"Game {app_id}",
            embedded=embedded,
            metadata_available=metadata,
            has_description=has_description,
            total_reviews=reviews,
        )

    result = Mock()
    result.all.return_value = [
        row(1),
        row(2, embedded=True),
        row(3, embedded=True),
        row(4, metadata=False),
        row(5, reviews=99),
        row(7),
    ]
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    targets = await backfill.inspect_targets(db, [1, 2, 3, 4, 5, 6, 7], {3: {}, 7: {}})
    assert [target["status"] for target in targets] == [
        "generate_and_sync",
        "sync_existing",
        "already_indexed",
        "missing_metadata",
        "below_review_floor",
        "missing_catalogue",
        "orphan_point",
    ]


@pytest.mark.asyncio
async def test_preview_makes_no_model_or_qdrant_writes(monkeypatch):
    @asynccontextmanager
    async def begin():
        yield

    db = SimpleNamespace(begin=begin, execute=AsyncMock())
    client = Mock()
    mock_model = AsyncMock()
    mock_upsert = AsyncMock()
    monkeypatch.setattr(backfill, "validate_game_collection", AsyncMock())
    monkeypatch.setattr(backfill, "get_game_point_payloads", AsyncMock(return_value={}))
    monkeypatch.setattr(
        backfill,
        "inspect_targets",
        AsyncMock(
            return_value=[
                {"steam_app_id": 20, "status": "generate_and_sync"},
            ]
        ),
    )
    monkeypatch.setattr(backfill, "generate_new_embeddings", mock_model)
    monkeypatch.setattr(backfill, "upsert_game_points", mock_upsert)
    summary = await backfill.run_backfill(db, client, [20], apply=False)
    assert summary["mode"] == "preview"
    assert summary["inserted_sql_vectors"] == 0
    assert summary["upserted_qdrant_points"] == 0
    assert str(db.execute.await_args.args[0]) == "SET TRANSACTION READ ONLY"
    mock_model.assert_not_awaited()
    mock_upsert.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_after_qdrant_failure_reuses_committed_vector(monkeypatch):
    committed = False
    indexed = {}
    fail_sync = True

    @asynccontextmanager
    async def begin():
        nonlocal committed
        yield
        committed = True

    async def inspect(*_args):
        status = "sync_existing" if committed else "generate_and_sync"
        return [{"steam_app_id": 20, "status": status}]

    async def payloads(*_args, **_kwargs):
        return indexed.copy()

    async def upsert(_client, points, **_kwargs):
        assert committed
        assert [point.id for point in points] == [20]
        if fail_sync:
            raise RuntimeError("synthetic Qdrant outage")
        indexed.update({point.id: point.payload for point in points})
        return len(points)

    record = EmbeddingSyncRecord(20, [1.0] + [0.0] * 383, "input", "Game", None, None)
    db = SimpleNamespace(begin=begin, execute=AsyncMock())
    client = Mock()
    model = AsyncMock(return_value=1)
    artifact = Mock()
    load = AsyncMock(return_value=[record])
    monkeypatch.setattr(backfill, "validate_game_collection", AsyncMock())
    monkeypatch.setattr(backfill, "get_game_point_payloads", payloads)
    monkeypatch.setattr(backfill, "inspect_targets", inspect)
    monkeypatch.setattr(backfill, "generate_new_embeddings", model)
    monkeypatch.setattr(backfill, "get_embedding_sync_batch", load)
    monkeypatch.setattr(backfill, "upsert_game_points", upsert)
    monkeypatch.setattr(backfill, "write_artifact", artifact)

    with pytest.raises(RuntimeError, match="synthetic Qdrant outage"):
        await backfill.run_backfill(db, client, [20], apply=True)
    artifact.assert_called_once()
    assert artifact.call_args.args[1]["inserted_sql_vectors"] == 1
    fail_sync = False
    result = await backfill.run_backfill(db, client, [20], apply=True)
    assert result["inserted_sql_vectors"] == 0
    assert result["upserted_qdrant_points"] == 1
    assert result["verified_qdrant_ids"] == [20]
    model.assert_awaited_once_with(db, [20])
    load.assert_awaited_with(db, batch_size=1, steam_app_ids=[20])

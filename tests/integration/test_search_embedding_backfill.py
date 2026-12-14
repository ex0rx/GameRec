"""Targeted backfill against a disposable PostgreSQL database and fake Qdrant."""

from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import select

from gamerec.core.config import settings
from gamerec.ml import embedding_model
from gamerec.models.game import Game
from gamerec.models.game_embedding import GameEmbedding
from gamerec.scripts import backfill_search_embeddings as backfill
from gamerec.services.game_embeddings import save_game_embeddings

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_bounded_backfill_persists_only_selected_games_and_reuses_current_vectors(
    pg_sessions, fake_embedding_model, monkeypatch
):
    vector = [1.0] + [0.0] * 383
    model = settings.embeddings_model_name
    revision = settings.embeddings_model_revision
    async with pg_sessions() as db, db.begin():
        db.add_all(
            Game(
                steam_app_id=app_id,
                name=f"Game {app_id}",
                short_description="Fictional strategy game",
                metadata_available=True,
                total_reviews=100,
            )
            for app_id in [10, 20, 30]
        )
        await db.flush()
        await save_game_embeddings(
            db, {20: vector}, {20: "saved_hash"}, model, revision
        )

    points = {}
    model_loader = Mock(return_value=fake_embedding_model)
    monkeypatch.setattr(embedding_model, "load_embedding_model", model_loader)
    monkeypatch.setattr(backfill, "validate_game_collection", AsyncMock())

    async def get_payloads(_client, app_ids, *, collection_name):
        return {app_id: points[app_id] for app_id in app_ids if app_id in points}

    async def upsert(_client, items, *, collection_name):
        # A separate session sees the embeddings before the external write.
        async with pg_sessions() as read:
            committed = set(await read.scalars(select(GameEmbedding.steam_app_id)))
        assert committed == {10, 20}
        points.update({point.id: point.payload for point in items})
        return len(items)

    monkeypatch.setattr(backfill, "get_game_point_payloads", get_payloads)
    monkeypatch.setattr(backfill, "upsert_game_points", upsert)
    async with pg_sessions() as db:
        preview = await backfill.run_backfill(db, Mock(), [10, 20], apply=False)
        assert [item["status"] for item in preview["targets"]] == [
            "generate_and_sync",
            "sync_existing",
        ]
        model_loader.assert_not_called()
        applied = await backfill.run_backfill(db, Mock(), [10, 20], apply=True)
        assert applied["inserted_sql_vectors"] == 1
        assert applied["upserted_qdrant_points"] == 2
        assert applied["verified_qdrant_ids"] == [10, 20]
        reapplied = await backfill.run_backfill(db, Mock(), [10, 20], apply=True)
        assert reapplied["inserted_sql_vectors"] == 0
        assert reapplied["upserted_qdrant_points"] == 0
        assert reapplied["verified_qdrant_ids"] == [10, 20]
        model_loader.assert_called_once_with()

    assert points[20]["input_hash"] == "saved_hash"
    assert "Title: Game 10" in fake_embedding_model.calls[0][0]
    assert len(fake_embedding_model.calls[0]) == 1

    async with pg_sessions() as db, db.begin():
        assert (
            await save_game_embeddings(
                db,
                {20: vector},
                {20: "new_hash"},
                model,
                revision,
                overwrite_existing=False,
            )
            == 0
        )
        current = await db.get(GameEmbedding, (20, model, revision))
        assert current.input_hash == "saved_hash"

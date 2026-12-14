"""Check the actual PostgreSQL full-text expression on an isolated catalogue."""

from datetime import date
from unittest.mock import AsyncMock, sentinel

import pytest

from gamerec.models.game import Game
from gamerec.services import experimental_search as service
from gamerec.services.search_filters import SearchFilters

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_postgres_lexical_matches_non_title_and_exact_title(pg_sessions):
    async with pg_sessions() as db:
        db.add_all(
            [
                Game(
                    steam_app_id=1,
                    name="Catalogue Example",
                    short_description="Explore a first-person shooter campaign",
                    genres=["Action"],
                    total_reviews=1_000,
                ),
                Game(
                    steam_app_id=2,
                    name="First Person Shooter",
                    short_description="A spreadsheet game",
                    genres=["Strategy"],
                    total_reviews=200,
                ),
                Game(
                    steam_app_id=3,
                    name="First Person Shooter Strategy",
                    short_description="A spreadsheet game",
                    genres=["Strategy"],
                    total_reviews=200,
                ),
                Game(
                    steam_app_id=4,
                    name="Missing Reviews",
                    short_description="A first-person shooter",
                    total_reviews=99,
                ),
                Game(
                    steam_app_id=5,
                    name="Catalogue Example Label",
                    categories=["First-Person Shooter"],
                    total_reviews=1_000,
                ),
            ]
        )
        await db.commit()

        lexical = await service.retrieve_lexical_candidates(db, "fPs")
        assert [row["steam_app_id"] for row in lexical.candidates] == [1, 5]
        assert lexical.candidates[0]["score"] > lexical.candidates[1]["score"]
        assert lexical.exact_title_ids == frozenset()

        exact = await service.retrieve_lexical_candidates(db, "First Person Shooter")
        assert exact.exact_title_ids == {2}
        assert [row["steam_app_id"] for row in exact.candidates] == [2, 1, 5]


async def test_unindexed_lexical_and_indexed_semantic_share_filters(
    pg_sessions, monkeypatch
):
    async with pg_sessions() as db:
        db.add_all(
            [
                Game(
                    steam_app_id=i,
                    name=f"Catalogue Example {i}",
                    short_description="First-person shooter"
                    if i in {11, 13, 14}
                    else None,
                    genres=["Action", "RPG"] if i != 13 else ["Strategy"],
                    categories=["Co-op"],
                    release_date=date(2020, 1, 1) if i != 14 else date(2019, 12, 31),
                    total_reviews=1_000 if i != 15 else 100,
                )
                for i in (11, 12, 13, 14, 15)
            ]
        )
        await db.commit()

        retrieve_semantic = AsyncMock(
            return_value=[
                {"steam_app_id": i, "name": f"Catalogue example {i}", "score": 0.7}
                for i in (12, 13, 15)
            ]
        )
        monkeypatch.setattr(service, "search_games_by_embedding", retrieve_semantic)
        filters = SearchFilters(
            genres=["ACTION", "Adventure"],
            categories=["co-op"],
            release_year_from=2020,
            release_year_to=2020,
            min_reviews=101,
        )
        result = await service.experimental_search_games(
            db, sentinel.client, "fps", [0.0], mode="hybrid", filters=filters
        )
        assert result.lexical_eligible_ids == {11}
        assert result.semantic_eligible_ids == {12}
        assert result.retrieved_ids == {11, 12, 13, 14, 15}
        assert [entry.steam_app_id for entry in result.ranked] == [11, 12]
        assert [entry.similarity_score for entry in result.ranked] == [0.0, 0.7]


async def test_search_index_migration_matches_model_and_uses_literal_review_floor(
    pg_sessions,
):
    import importlib
    from pathlib import Path

    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text
    from sqlalchemy.dialects import postgresql

    from gamerec.db import Base

    path = Path(__file__).resolve().parents[2] / (
        "migrations/versions/d2a83c649fe1_index_game_search_document.py"
    )
    spec = importlib.util.spec_from_file_location("phase_b_migration", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)

    async with pg_sessions() as db, db.begin():
        db.add(
            Game(
                steam_app_id=77,
                name="Kept title",
                short_description="First person shooter",
                total_reviews=500,
            )
        )
    async with pg_sessions.kw["bind"].begin() as connection:

        def migrate(sync_connection, operation):
            with Operations.context(MigrationContext.configure(sync_connection)):
                getattr(revision, operation)()

        await connection.run_sync(migrate, "downgrade")
        assert (
            await connection.scalar(
                text("SELECT to_regclass('ix_games_review_eligible_search_document')")
            )
            is None
        )
        await connection.run_sync(migrate, "upgrade")
        assert (
            await connection.scalar(
                text("SELECT name FROM games WHERE steam_app_id = 77")
            )
            == "Kept title"
        )
        assert (
            await connection.run_sync(
                lambda conn: compare_metadata(
                    MigrationContext.configure(conn), Base.metadata
                )
            )
            == []
        )
        await connection.execute(text("SET LOCAL enable_seqscan = off"))
        statement = service.lexical_candidates_statement("fps").compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
        plan = (await connection.scalars(text(f"EXPLAIN {statement}"))).all()
        assert "ix_games_review_eligible_search_document" in "\n".join(plan)

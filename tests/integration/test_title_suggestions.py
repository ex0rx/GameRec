"""Actual SQL and reversible index migration in UUID-isolated PostgreSQL only."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, select, text

from gamerec.db import Base
from gamerec.models import Game, User, UserGame, UserGamePreference
from gamerec.services.title_suggestions import get_title_suggestions

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
INDEX = "ix_games_name_lower_trgm"
REVISION_PATH = (
    Path(__file__).resolve().parents[2]
    / "migrations/versions/4a8c9d12e607_add_title_suggestion_index.py"
)
spec = importlib.util.spec_from_file_location("title_revision", REVISION_PATH)
revision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(revision)


async def seed(sessions):
    async with sessions() as db, db.begin():
        db.add_all(
            [
                Game(steam_app_id=1, name="Monster", total_reviews=1),
                Game(steam_app_id=2, name="MONSTER", total_reviews=2),
                Game(steam_app_id=3, name="Monster Hunter", total_reviews=1000),
                Game(steam_app_id=4, name="Monster Alpha", total_reviews=20),
                Game(steam_app_id=5, name="Monster Alpha", total_reviews=20),
                Game(steam_app_id=6, name="The Monster", total_reviews=1000000),
                Game(steam_app_id=7, name="Monster Unknown", total_reviews=None),
                Game(steam_app_id=8, name="100% Monster", total_reviews=8),
                Game(steam_app_id=9, name="100x Monster", total_reviews=9),
                Game(steam_app_id=10, name="Monster_Quest", total_reviews=10),
                Game(steam_app_id=11, name="MonsterXQuest", total_reviews=11),
                Game(steam_app_id=12, name="Monster/Quest", total_reviews=12),
                Game(steam_app_id=13, name="   ", total_reviews=99999999),
            ]
        )


async def test_actual_title_tiers_reviews_duplicates_and_limits(pg_sessions, pg_client):
    await seed(pg_sessions)
    response = await pg_client.get("/search/games/suggest", params={"q": "  mOnStEr  "})
    assert response.status_code == 200  # No Steam session required.
    ids = [row["steam_app_id"] for row in response.json()["suggestions"]]
    assert ids == [2, 1, 3, 4, 5, 12, 11, 10]
    # Exact wins over high-review prefix, and substring's million reviews stay below prefix.
    async with pg_sessions() as db:
        for _ in range(2):
            assert [
                game.steam_app_id
                for game in await get_title_suggestions(db, "monster", 8)
            ] == ids
        assert [
            game.steam_app_id for game in await get_title_suggestions(db, "monster", 2)
        ] == [2, 1]
    duplicate = [
        row for row in response.json()["suggestions"] if row["name"] == "Monster Alpha"
    ]
    assert [row["steam_app_id"] for row in duplicate] == [4, 5]
    assert all(
        set(row) == {"steam_app_id", "name"} for row in response.json()["suggestions"]
    )


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("100%", [8]),
        ("monster_", [10]),
        ("monster/", [12]),
        ("hunter", [3]),
        ("zzunmatched", []),
        ("ab", []),
        ("  ", []),
    ],
)
async def test_actual_literal_substring_and_graceful_empty(
    pg_sessions, query, expected
):
    await seed(pg_sessions)
    async with pg_sessions() as db:
        assert [
            game.steam_app_id for game in await get_title_suggestions(db, query)
        ] == expected


async def migrate(sessions, direction):
    def apply(connection):
        with Operations.context(MigrationContext.configure(connection)):
            getattr(revision, direction)()

    async with sessions.kw["bind"].begin() as connection:
        await connection.run_sync(apply)


async def test_index_migration_preserves_existing_data_and_matches_models(pg_sessions):
    assert revision.down_revision == "7c91f6a2d804"
    identity = "76561190000000001"
    synced = datetime(2026, 1, 1, tzinfo=UTC)
    async with pg_sessions() as db, db.begin():
        db.add(User(steamid64=identity, library_last_synced_at=synced))
        db.add(Game(steam_app_id=77, name="Existing title", total_reviews=123))
        await db.flush()
        db.add(
            UserGame(steamid64=identity, steam_app_id=77, playtime_forever_minutes=1234)
        )
        db.add(
            UserGamePreference(steamid64=identity, steam_app_id=77, preference="liked")
        )

    async def snapshot():
        async with pg_sessions() as db:
            return (
                (await db.get(User, identity)).library_last_synced_at,
                (await db.scalar(select(Game).where(Game.steam_app_id == 77))).name,
                (await db.get(UserGame, (identity, 77))).playtime_forever_minutes,
                (await db.get(UserGamePreference, (identity, 77))).preference,
            )

    before = await snapshot()
    async with pg_sessions.kw["bind"].connect() as connection:
        before_tables = await connection.run_sync(
            lambda conn: set(inspect(conn).get_table_names())
        )
    await migrate(pg_sessions, "downgrade")
    assert await snapshot() == before
    async with pg_sessions.kw["bind"].connect() as connection:
        assert (
            await connection.scalar(
                text("SELECT count(*) FROM pg_extension WHERE extname='pg_trgm'")
            )
            == 1
        )
        assert (
            await connection.scalar(
                text("SELECT to_regclass('public.ix_games_name_lower_trgm')")
            )
            is None
        )
    await migrate(pg_sessions, "upgrade")
    # Existing extension case is explicitly idempotent; only the index is new.
    assert await snapshot() == before
    async with pg_sessions.kw["bind"].connect() as connection:
        assert (
            await connection.run_sync(lambda conn: set(inspect(conn).get_table_names()))
            == before_tables
        )
        assert (
            await connection.run_sync(
                lambda conn: compare_metadata(
                    MigrationContext.configure(conn), Base.metadata
                )
            )
            == []
        )
        index = await connection.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE indexname=:name"),
            {"name": INDEX},
        )
        assert "USING gin" in index and "lower(name) gin_trgm_ops" in index
    await migrate(pg_sessions, "downgrade")
    assert await snapshot() == before

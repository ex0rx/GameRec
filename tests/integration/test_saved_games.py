"""Saved Games endpoint and migration behavior against disposable PostgreSQL."""

import asyncio
import importlib.util
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import event, func, inspect, select

from gamerec.db import Base
from gamerec.models import Game, SavedGame, User, UserGame, UserGamePreference

ROOT = "/users/me/saved-games"
USER = "76561190000000001"
OTHER = "76561190000000002"
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def seed(sessions):
    async with sessions() as db, db.begin():
        db.add_all([User(steamid64=USER), User(steamid64=OTHER)])
        db.add_all(
            [
                Game(
                    steam_app_id=10,
                    name="Owned title",
                    genres=["RPG"],
                    release_date=date(2019, 1, 2),
                ),
                Game(steam_app_id=20, name="Unowned title"),
                Game(steam_app_id=30, name="Another title"),
            ]
        )
        await db.flush()
        db.add(UserGame(steamid64=USER, steam_app_id=10, playtime_forever_minutes=123))
        db.add(UserGamePreference(steamid64=USER, steam_app_id=10, preference="liked"))


async def test_concurrent_duplicate_saves_and_removal_are_idempotent(
    pg_sessions, pg_client, authenticate_pg_client
):
    await seed(pg_sessions)
    await authenticate_pg_client(USER)
    # Use a separate DB session per request through the application's dependency.
    results = await asyncio.gather(*(pg_client.put(f"{ROOT}/20") for _ in range(8)))
    assert [response.status_code for response in results] == [204] * 8
    first = (await pg_client.get(ROOT)).json()["games"][0]
    assert first["steam_app_id"] == 20
    assert (await pg_client.put(f"{ROOT}/20")).status_code == 204
    assert (await pg_client.get(ROOT)).json()["games"] == [first]
    async with pg_sessions() as db:
        assert await db.scalar(select(func.count()).select_from(SavedGame)) == 1
    for _ in range(2):
        assert (await pg_client.delete(f"{ROOT}/20")).status_code == 204
    assert (await pg_client.get(ROOT)).json() == {
        "total": 0,
        "limit": 50,
        "offset": 0,
        "games": [],
    }
    for method in ("PUT", "DELETE"):
        response = await pg_client.request(method, f"{ROOT}/999")
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
    async with pg_sessions() as db:
        assert await db.get(UserGame, (USER, 20)) is None
        assert await db.get(UserGamePreference, (USER, 20)) is None
        assert (await db.get(UserGame, (USER, 10))).playtime_forever_minutes == 123
        assert (await db.get(UserGamePreference, (USER, 10))).preference == "liked"


async def test_account_isolation_and_real_csrf_boundary(
    pg_sessions, pg_client, authenticate_pg_client
):
    await seed(pg_sessions)
    await authenticate_pg_client(USER)
    assert (await pg_client.put(f"{ROOT}/10")).status_code == 204
    await authenticate_pg_client(OTHER)
    assert (await pg_client.get(ROOT)).json()["games"] == []
    assert (await pg_client.delete(f"{ROOT}/10")).status_code == 204
    assert (await pg_client.put(f"{ROOT}/20")).status_code == 204
    assert (
        await pg_client.put(
            f"{ROOT}/30", headers={"Origin": "https://untrusted.invalid"}
        )
    ).status_code == 403
    status = await pg_client.get(
        f"{ROOT}/status", params={"app_ids": [10, 20, 30, 999]}
    )
    assert status.json() == {"saved_app_ids": [20]}
    assert status.headers["referrer-policy"] == "no-referrer"
    await authenticate_pg_client(USER)
    assert [
        game["steam_app_id"] for game in (await pg_client.get(ROOT)).json()["games"]
    ] == [10]
    await pg_client.post("/auth/logout")
    assert (await pg_client.get(ROOT)).status_code == 401


async def test_stable_pagination_and_batched_status_use_bounded_queries(
    pg_sessions, pg_client, authenticate_pg_client
):
    await seed(pg_sessions)
    async with pg_sessions() as db, db.begin():
        db.add_all(
            [
                SavedGame(
                    steamid64=USER, steam_app_id=30, created_at=CREATED.replace(day=2)
                ),
                SavedGame(steamid64=USER, steam_app_id=20, created_at=CREATED),
                SavedGame(steamid64=USER, steam_app_id=10, created_at=CREATED),
                SavedGame(steamid64=OTHER, steam_app_id=20, created_at=CREATED),
            ]
        )
    await authenticate_pg_client(USER)
    queries = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "saved_games" in statement.lower():
            queries.append(statement)

    engine = pg_sessions.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        first = await pg_client.get(ROOT, params={"limit": 1})
        assert first.status_code == 200
        assert len(queries) == 2
        assert first.json()["total"] == 3
        assert first.json()["games"][0]["steam_app_id"] == 30
        second = (await pg_client.get(ROOT, params={"limit": 2, "offset": 1})).json()
        assert [game["steam_app_id"] for game in second["games"]] == [10, 20]
        assert second["games"][0] == {
            "steam_app_id": 10,
            "name": "Owned title",
            "genres": ["RPG"],
            "release_date": "2019-01-02",
            "created_at": "2026-01-01T00:00:00Z",
        }
        assert second["games"][1]["genres"] == []
        assert second["games"][1]["release_date"] is None
        assert (await pg_client.get(ROOT, params={"offset": 99})).json()["games"] == []
        queries.clear()
        status = await pg_client.get(
            f"{ROOT}/status", params={"app_ids": [20, 20, 10, 999]}
        )
        tab = status.json()["saved_app_ids"]
        assert len(tab) == 2 and set(tab) == {10, 20}
        assert len(queries) == 1
    finally:
        event.remove(engine, "before_cursor_execute", capture)


async def test_additive_saved_games_migration_preserves_other_data(pg_sessions):
    path = (
        Path(__file__).resolve().parents[2]
        / "migrations/versions/c61f49b72ae3_add_saved_games.py"
    )
    spec = importlib.util.spec_from_file_location("saved_games_revision", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    assert revision.down_revision == "4a8c9d12e607"
    engine = pg_sessions.kw["bind"]
    await seed(pg_sessions)

    async def tables():
        async with engine.connect() as connection:
            return await connection.run_sync(
                lambda conn: set(inspect(conn).get_table_names())
            )

    async def migrate(operation):
        def apply(connection):
            with Operations.context(MigrationContext.configure(connection)):
                operation()

        async with engine.begin() as connection:
            await connection.run_sync(apply)

    async def snapshot():
        async with pg_sessions() as db:
            return (
                await db.scalar(select(Game.name).where(Game.steam_app_id == 10)),
                (await db.get(UserGame, (USER, 10))).playtime_forever_minutes,
                (await db.get(UserGamePreference, (USER, 10))).preference,
                await db.scalar(select(func.count()).select_from(User)),
            )

    initial_tables = await tables()
    before = await snapshot()
    # The fixture starts from registered model metadata. Remove only that empty
    # table so the upgrade runs against the previous schema and existing rows.
    await migrate(revision.downgrade)
    assert await tables() == initial_tables - {"saved_games"}
    await migrate(revision.upgrade)
    assert await tables() == initial_tables
    assert await snapshot() == before
    async with engine.connect() as connection:
        assert (
            await connection.run_sync(
                lambda conn: compare_metadata(
                    MigrationContext.configure(conn), Base.metadata
                )
            )
            == []
        )
    async with pg_sessions() as db, db.begin():
        db.add(SavedGame(steamid64=USER, steam_app_id=10))
    await migrate(revision.downgrade)
    assert await tables() == initial_tables - {"saved_games"}
    assert await snapshot() == before

"""Actual PostgreSQL catalogue and ownership joins in disposable databases."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import event, select

from gamerec.models import Game, User, UserGame, UserGamePreference
from gamerec.services.game_details import get_game_library_context

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
USER = "76561190000000001"
OTHER = "76561190000000002"
SYNCED = datetime(2026, 1, 1, tzinfo=UTC)


async def seed(sessions):
    async with sessions() as db, db.begin():
        db.add_all(
            [User(steamid64=USER, library_last_synced_at=SYNCED), User(steamid64=OTHER)]
        )
        db.add_all(
            [
                Game(
                    steam_app_id=10,
                    name="Stored title",
                    short_description="<p>Explore &amp; build.</p><script>bad()</script>",
                    genres=[" RPG ", "RPG"],
                    categories=["Single-player", "#unresolved"],
                    release_date=date(2020, 1, 2),
                    developers=["Studio"],
                    publishers=["Publisher"],
                    total_reviews=123,
                    review_score_desc="Very Positive",
                ),
                Game(steam_app_id=20, name="Unowned title"),
                Game(steam_app_id=30, name="Sparse title"),
            ]
        )
        await db.flush()
        db.add_all(
            [
                UserGame(
                    steamid64=USER,
                    steam_app_id=10,
                    playtime_forever_minutes=1200,
                    playtime_2weeks_minutes=0,
                ),
                UserGame(
                    steamid64=OTHER,
                    steam_app_id=10,
                    playtime_forever_minutes=999,
                    playtime_2weeks_minutes=42,
                ),
                UserGame(
                    steamid64=OTHER, steam_app_id=20, playtime_forever_minutes=111
                ),
            ]
        )
        db.add_all(
            [
                UserGamePreference(
                    steamid64=USER, steam_app_id=10, preference="neutral"
                ),
                UserGamePreference(
                    steamid64=OTHER, steam_app_id=10, preference="disliked"
                ),
                UserGamePreference(steamid64=USER, steam_app_id=20, preference="liked"),
            ]
        )


async def test_real_public_query_is_minimal_plain_text_and_sparse(
    pg_sessions, pg_client
):
    await seed(pg_sessions)
    response = await pg_client.get("/games/10")
    assert response.status_code == 200
    body = response.json()
    assert body["short_description"] == "Explore & build."
    assert body["genres"] == ["RPG"]
    assert body["categories"] == ["Single-player"]
    assert body["release_date"] == "2020-01-02"
    assert body["total_reviews"] == 123
    assert "id" not in body and "header_image" not in body and USER not in response.text
    sparse = (await pg_client.get("/games/30")).json()
    assert sparse["short_description"] is None
    assert sparse["developers"] == [] and sparse["genres"] == []
    assert (await pg_client.get("/games/999")).status_code == 404


async def test_targeted_context_is_one_query_and_never_leaks_unowned_preferences(
    pg_sessions,
):
    await seed(pg_sessions)
    statements = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    engine = pg_sessions.kw["bind"]
    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with pg_sessions() as db:
            owned = await get_game_library_context(db, USER, 10)
        assert len(statements) == 1
        assert owned.owned and owned.preference == "neutral"
        assert (
            owned.playtime_forever_minutes == 1200
            and owned.playtime_2weeks_minutes == 0
        )
        async with pg_sessions() as db:
            unowned = await get_game_library_context(db, USER, 20)
            assert unowned.model_dump() == {
                "steam_app_id": 20,
                "owned": False,
                "playtime_forever_minutes": None,
                "playtime_2weeks_minutes": None,
                "preference": None,
                "preference_writes_allowed": False,
            }
            assert await get_game_library_context(db, USER, 999) is None
            other = await get_game_library_context(db, OTHER, 10)
            assert (
                other.preference == "disliked" and other.playtime_forever_minutes == 999
            )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)


async def test_real_session_preference_roundtrip_and_legacy_clear_preserve_storage(
    pg_sessions, pg_client, authenticate_pg_client
):
    await seed(pg_sessions)
    await authenticate_pg_client(USER)
    path = f"/users/{USER}/library/10"
    assert (await pg_client.get(path)).json()["preference"] == "neutral"
    assert (await pg_client.get(f"/users/{OTHER}/library/10")).status_code == 403
    assert (
        await pg_client.put(
            f"/users/{USER}/preferences/10", json={"preference": "liked"}
        )
    ).status_code == 200
    updated = await pg_client.get(path)
    assert updated.json()["preference"] == "liked"
    assert updated.headers["cache-control"] == "no-store"
    assert updated.headers["referrer-policy"] == "no-referrer"
    assert (await pg_client.delete(f"/users/{USER}/preferences/10")).status_code == 204
    assert (await pg_client.get(path)).json()["preference"] is None
    # Old unowned preferences stay available and clearable on existing endpoints.
    preferences = await pg_client.get(f"/users/{USER}/preferences")
    assert any(item["steam_app_id"] == 20 for item in preferences.json())
    assert (await pg_client.delete(f"/users/{USER}/preferences/20")).status_code == 204
    async with pg_sessions() as db:
        assert (await db.get(User, USER)).library_last_synced_at == SYNCED
        owned = await db.get(UserGame, (USER, 10))
        assert (owned.playtime_forever_minutes, owned.playtime_2weeks_minutes) == (
            1200,
            0,
        )
        assert await db.get(UserGame, (USER, 20)) is None
        assert len((await db.execute(select(UserGame))).scalars().all()) == 3
    await authenticate_pg_client(OTHER)
    assert (await pg_client.get(f"/users/{OTHER}/library/10")).json()[
        "preference"
    ] == "disliked"

"""One real-PostgreSQL authentication → sync → feedback → ranking → logout journey.

Only external Steam/Qdrant HTTP and post-import metadata enrichment are mocked.
Application authentication, ownership checks, transactions and ranking are real.
"""

import hashlib
import json
import os
from dataclasses import asdict
from datetime import UTC, date, datetime
from math import hypot, isfinite
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
from qdrant_client import AsyncQdrantClient
from sqlalchemy import func, select

from gamerec.api import auth, users
from gamerec.core.auth_security import token_hash
from gamerec.core.config import settings
from gamerec.main import app
from gamerec.models import (
    AuthSession,
    Game,
    GameEmbedding,
    User,
    UserGame,
    UserGamePreference,
)
from gamerec.services import manual_library_sync as sync
from gamerec.services import personalised_recommendation as recommendations
from gamerec.services.hybrid_user_recommendation import (
    RankedCandidate,
    build_user_affinity_profile,
    get_global_genre_statistics,
    get_user_affinity_metadata,
)
from gamerec.services.user_profile import build_user_profile_vector
from tests.integration.test_auth_sessions import complete
from tests.test_steam_openid import VALID_DIRECT, xrds

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
USER = "76561190000000001"  # Synthetic only; never the configured development account.
ORIGIN = "http://localhost:5173"
PLAYTIME = {10: 1200, 20: 300, 30: 300}


class RankingClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 15, tzinfo=UTC)


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str).encode()
    ).hexdigest()


async def test_authenticated_sync_feedback_and_logout_journey(
    pg_sessions, pg_client, monkeypatch, tmp_path
):
    for field, value in {
        "auth_enabled": True,
        "auth_public_base_url": ORIGIN + "/api",
        "auth_frontend_origin": ORIGIN,
        "auth_success_path": "/discover",
        "auth_cookie_secure": False,
        "auth_session_cookie_name": "gamerec_session",
        "auth_login_cookie_name": "gamerec_login",
        "embeddings_vector_size": 3,
    }.items():
        monkeypatch.setattr(settings, field, value)
    pg_client.headers["Origin"] = ORIGIN
    # Freeze ranking's release-age date, not authentication/nonces or sync time.
    monkeypatch.setattr(recommendations, "datetime", RankingClock)
    coordinator = sync.LibrarySyncCoordinator()

    async def current_coordinator():
        return coordinator

    monkeypatch.setitem(
        app.dependency_overrides, users.get_sync_coordinator, current_coordinator
    )
    original_client = httpx.AsyncClient
    steam_clients, remote_calls = [], []

    def respond(request):
        assert request.url.scheme == "https"
        if request.url.host == "steamcommunity.com" and request.method == "POST":
            assert request.url.path == "/openid/login"
            assert parse_qs(request.content.decode())["openid.mode"] == [
                "check_authentication"
            ]
            remote_calls.append("assertion_verification")
            return httpx.Response(200, content=VALID_DIRECT)
        if request.url.host == "steamcommunity.com" and request.method == "GET":
            assert request.url.path == f"/openid/id/{USER}"
            remote_calls.append("identity_discovery")
            return httpx.Response(200, content=xrds())
        assert request.url.host == "api.steampowered.com"
        assert request.url.path == "/IPlayerService/GetOwnedGames/v1/"
        assert request.url.params["steamid"] == USER
        remote_calls.append("owned_games")
        return httpx.Response(
            200,
            json={
                "response": {
                    "game_count": 3,
                    "games": [
                        {
                            "appid": appid,
                            "name": f"Synthetic {appid}",
                            "playtime_forever": minutes,
                            "playtime_2weeks": 0,
                        }
                        for appid, minutes in PLAYTIME.items()
                    ],
                }
            },
        )

    def steam_client(**kwargs):
        client = original_client(transport=httpx.MockTransport(respond), **kwargs)
        steam_clients.append(client)
        return client

    # The real verifier and importer share HTTPX's module, so one bounded transport
    # supplies all expected remote interactions; unexpected endpoints fail above.
    monkeypatch.setattr(auth.httpx, "AsyncClient", steam_client)
    enrichment = AsyncMock(return_value=0)
    monkeypatch.setattr(sync, "get_steam_metadata", enrichment)
    vectors = {
        10: [1.0, 0.0, 0.0],
        20: [0.0, 1.0, 0.0],
        30: [0.0, 0.0, 1.0],
        101: [1.0, 0.0, 0.0],
        102: [0.0, 1.0, 0.0],
    }
    genres = {10: "Action", 20: "Puzzle", 30: "Strategy", 101: "Action", 102: "Puzzle"}
    async with pg_sessions() as db:
        db.add_all(
            Game(
                steam_app_id=appid,
                name=f"Synthetic {appid}",
                genres=[genres[appid]],
                categories=["Single-player"],
                total_reviews=1000,
                total_positive=900,
                total_negative=100,
                metadata_available=True,
                metadata_synced_at=datetime(2020, 1, 1, tzinfo=UTC),
                release_date=date(2020, 1, 1),
            )
            for appid in vectors
        )
        await db.commit()
        db.add_all(
            GameEmbedding(
                steam_app_id=appid,
                model_name=settings.embeddings_model_name,
                model_revision=settings.embeddings_model_revision,
                input_hash="a" * 64,
                embedding=vector,
            )
            for appid, vector in vectors.items()
        )
        await db.commit()
        assert await db.scalar(select(func.count()).select_from(User)) == 0
        assert await db.scalar(select(func.count()).select_from(UserGame)) == 0

    assert (await pg_client.get(f"/users/{USER}/library")).status_code == 401
    _, callback = await complete(pg_client)
    assert callback.headers["location"] == ORIGIN + "/discover"
    assert remote_calls == ["assertion_verification", "identity_discovery"]
    assert (await pg_client.get("/auth/me")).json() == {"steamid64": USER}
    session_token = pg_client.cookies.get("gamerec_session")
    async with pg_sessions() as db:
        session = await db.get(AuthSession, token_hash(session_token))
        assert session is not None and session.token_hash != session_token
        assert (await db.get(User, USER)).library_last_synced_at is None
    empty = await pg_client.get(f"/users/{USER}/library")
    assert empty.json()["total_games"] == 0 and empty.json()["sync_allowed"] is True

    imported = await pg_client.post(f"/users/{USER}/library/sync")
    assert imported.status_code == 200
    assert imported.json()["processed_games"] == imported.json()["total_games"] == 3
    persisted = await pg_client.get(f"/users/{USER}/library")
    assert (
        persisted.json()["library_last_synced_at"]
        == imported.json()["library_last_synced_at"]
    )
    assert {
        game["steam_app_id"]: game["playtime_forever_minutes"]
        for game in persisted.json()["games"]
    } == PLAYTIME
    cooldown = await pg_client.post(f"/users/{USER}/library/sync")
    assert cooldown.status_code == 429 and int(cooldown.headers["Retry-After"]) > 0
    assert remote_calls.count("owned_games") == 1
    assert coordinator.pending == set()
    enrichment.assert_awaited_once()

    clients = []

    def qdrant():
        client = AsyncMock(spec=AsyncQdrantClient)
        client.query_points.return_value = SimpleNamespace(
            points=[
                SimpleNamespace(
                    id=appid, score=0.5, payload={"name": f"Synthetic {appid}"}
                )
                for appid in (101, 102)
            ]
        )
        clients.append(client)
        return client

    monkeypatch.setattr(recommendations, "get_qdrant_client", qdrant)

    async def fixed_inputs():
        async with pg_sessions() as db:
            catalogue = (
                await db.scalars(select(Game).order_by(Game.steam_app_id))
            ).all()
            embeddings = (
                await db.scalars(
                    select(GameEmbedding).order_by(GameEmbedding.steam_app_id)
                )
            ).all()
            games = [
                [getattr(game, column.name) for column in Game.__table__.columns]
                for game in catalogue
            ]
            embedded = [
                [
                    getattr(row, column.name)
                    for column in GameEmbedding.__table__.columns
                ]
                for row in embeddings
            ]
            playtime = (
                await db.execute(
                    select(
                        UserGame.steam_app_id,
                        UserGame.playtime_forever_minutes,
                        UserGame.playtime_2weeks_minutes,
                    ).order_by(UserGame.steam_app_id)
                )
            ).all()
            synced = (await db.get(User, USER)).library_last_synced_at
            return fingerprint(
                [games, embedded, [tuple(row) for row in playtime], synced]
            )

    inputs = await fixed_inputs()
    stages = {}

    async def evaluate(stage, expected_preference):
        response = await pg_client.post("/recommendations", json={"steamid64": USER})
        assert response.status_code == 200
        ranked = [RankedCandidate(**game) for game in response.json()["games"]]
        assert [game.hybrid_score for game in ranked] == sorted(
            [game.hybrid_score for game in ranked], reverse=True
        )
        async with pg_sessions() as db:
            vector, owned = await build_user_profile_vector(db, USER)
            saved = await db.get(UserGamePreference, (USER, 10))
            assert (
                saved.preference if saved is not None else None
            ) == expected_preference
            metadata = await get_user_affinity_metadata(db, USER)
            count, genre_counts = await get_global_genre_statistics(db)
            affinity = build_user_affinity_profile(
                metadata, total_games=count, genre_counts=genre_counts
            )
        assert owned == {10, 20, 30}
        assert hypot(*vector) == pytest.approx(1)
        assert all(isfinite(value) for value in vector)
        for game in ranked:
            assert all(
                isfinite(value)
                for key, value in asdict(game).items()
                if key not in {"steam_app_id", "name"}
            )
        assert await fixed_inputs() == inputs
        # A separate HTTP read/session reload observes persisted state, not a write response.
        reload = await pg_client.get(f"/users/{USER}/library")
        assert (
            next(game for game in reload.json()["games"] if game["steam_app_id"] == 10)[
                "preference"
            ]
            == expected_preference
        )
        stages[stage] = {
            "profile": vector,
            "genres_affinity": affinity.genres_score,
            "games": [asdict(game) for game in ranked],
            "fixed_inputs_sha256": inputs,
        }
        return {game.steam_app_id: game for game in ranked}, vector, affinity

    baseline, base_profile, base_affinity = await evaluate("unrated", None)
    assert baseline[101].similarity_score > baseline[102].similarity_score
    preference_url = f"/users/{USER}/preferences/10"
    assert (
        await pg_client.put(preference_url, json={"preference": "liked"})
    ).status_code == 200
    liked, liked_profile, _liked_affinity = await evaluate("liked", "liked")
    assert liked_profile[0] > base_profile[0]
    assert liked[101].similarity_score > baseline[101].similarity_score
    assert liked[101].hybrid_score > baseline[101].hybrid_score
    assert liked[101].hybrid_score > liked[102].hybrid_score

    assert (
        await pg_client.put(preference_url, json={"preference": "disliked"})
    ).status_code == 200
    disliked, disliked_profile, disliked_affinity = await evaluate(
        "disliked", "disliked"
    )
    assert disliked_profile[0] < 0
    assert disliked[101].similarity_score < 0
    assert disliked[101].affinity_score < liked[101].affinity_score
    assert disliked_affinity.genres_score["Action"] < 0
    assert disliked[101].hybrid_score < baseline[101].hybrid_score
    for stage in (liked, disliked):
        for appid in (101, 102):
            for field in ("popularity_score", "review_quality", "recency_score"):
                assert getattr(stage[appid], field) == getattr(baseline[appid], field)

    assert (await pg_client.delete(preference_url)).status_code == 204
    restored, restored_profile, restored_affinity = await evaluate("cleared", None)
    assert restored_profile == pytest.approx(base_profile)
    assert restored_affinity == base_affinity
    assert restored == baseline
    assert (await pg_client.get(f"/users/{USER}/preferences")).json() == []
    assert remote_calls.count("owned_games") == 1  # Feedback never reruns ingestion.
    assert len(clients) == 4
    for client in clients:
        client.close.assert_awaited_once()
        assert client.query_points.await_args_list[0].kwargs["limit"] == 5000
        assert all(
            call.kwargs["limit"] == 100
            for call in client.query_points.await_args_list[1:]
        )
    assert all(client.is_closed for client in steam_clients)

    assert (await pg_client.post("/auth/logout")).status_code == 204
    assert (await pg_client.get("/auth/me")).status_code == 401
    async with pg_sessions() as db:
        assert await db.get(AuthSession, token_hash(session_token)) is None
    assert (await pg_client.get(f"/users/{USER}/library")).status_code == 401
    assert (
        await pg_client.post("/recommendations", json={"steamid64": USER})
    ).status_code == 401
    assert (
        await pg_client.put(preference_url, json={"preference": "liked"})
    ).status_code == 401
    assert (await pg_client.post(f"/users/{USER}/library/sync")).status_code == 401
    assert remote_calls.count("owned_games") == 1 and len(clients) == 4
    assert await fixed_inputs() == inputs

    output = Path(os.environ.get("GAMEREC_VERIFICATION_OUTPUT_DIR", str(tmp_path)))
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "evidence": "isolated PostgreSQL journey; Steam/Qdrant external services mocked",
        "steam_http_calls": remote_calls,
        "profile_dimensions": 3,
        "owned_games": 3,
        "target_playtime_minutes": PLAYTIME[10],
        "preference_lifecycle": ["unrated", "liked", "disliked", "cleared"],
        "stages": stages,
        "clearing_restores_baseline": True,
        "logout_revokes_session": True,
        "live_steam_login": False,
    }
    encoded = json.dumps(report, indent=2, allow_nan=False)
    assert USER not in encoded and session_token not in encoded
    (output / "deterministic_journey.json").write_text(encoded + "\n")

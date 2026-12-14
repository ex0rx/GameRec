"""Real session/PG/history/ranking context; only Qdrant and Ollama are mocked."""

from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from gamerec.api import recommendations as routes
from gamerec.core.config import settings
from gamerec.ml.similarity import cosine_similarity
from gamerec.models import Game, GameEmbedding, User, UserGame, UserGamePreference
from gamerec.schemas.recommendation_explanation import RecommendationExplanationResponse
from gamerec.services import personalised_recommendation as pipeline
from gamerec.services.personalised_recommendation import get_user_recommendations

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
USER = "76561190000000001"  # Synthetic accounts only.
OTHER = "76561190000000002"
PATH = "/recommendations/explanations"
SYNC_TIME = datetime(2026, 1, 1, tzinfo=UTC)
VECTORS = {
    10: [1.0, 0.0],
    20: [0.8, 0.6],
    30: [0.9, 0.1],
    40: [1.0, 0.0],
    100: [1.0, 0.0],
    101: [0.0, 1.0],
}


async def test_real_session_context_is_account_scoped_and_reflects_saved_feedback(
    pg_sessions, pg_client, authenticate_pg_client, monkeypatch
):
    monkeypatch.setattr(settings, "embeddings_vector_size", 2)
    async with pg_sessions() as db:
        db.add_all(
            [
                User(steamid64=USER, library_last_synced_at=SYNC_TIME),
                User(steamid64=OTHER, library_last_synced_at=SYNC_TIME),
            ]
        )
        db.add_all(
            Game(
                steam_app_id=appid,
                name=f"Stored {appid}",
                short_description="Cooperative exploration and adventure.",
                genres=["Adventure"],
                categories=["Co-op"],
                total_reviews=1000,
                total_positive=900,
                total_negative=100,
            )
            for appid in VECTORS
        )
        await db.flush()
        db.add_all(
            GameEmbedding(
                steam_app_id=appid,
                model_name=settings.embeddings_model_name,
                model_revision=settings.embeddings_model_revision,
                input_hash="synthetic",
                embedding=vector,
            )
            for appid, vector in VECTORS.items()
        )
        db.add_all(
            [
                UserGame(steamid64=USER, steam_app_id=10, playtime_forever_minutes=0),
                UserGame(
                    steamid64=USER, steam_app_id=20, playtime_forever_minutes=1200
                ),
                UserGame(
                    steamid64=USER, steam_app_id=30, playtime_forever_minutes=100000
                ),
                UserGame(
                    steamid64=OTHER, steam_app_id=40, playtime_forever_minutes=500
                ),
                UserGamePreference(steamid64=USER, steam_app_id=10, preference="liked"),
                UserGamePreference(
                    steamid64=USER, steam_app_id=30, preference="disliked"
                ),
                UserGamePreference(
                    steamid64=OTHER, steam_app_id=40, preference="liked"
                ),
            ]
        )
        await db.commit()

    clients = []

    def qdrant_client():
        client = SimpleNamespace(close=AsyncMock())
        clients.append(client)
        return client

    async def retrieve(**kwargs):
        # The actual profile is scored against fixed candidates; owned/profile/affinity
        # loading, review eligibility and all ranking functions remain real.
        return SimpleNamespace(
            candidates=[
                {
                    "steam_app_id": appid,
                    "name": f"Stored {appid}",
                    "score": cosine_similarity(
                        kwargs["user_profile_vector"], VECTORS[appid]
                    ),
                }
                for appid in [100, 101]
            ]
        )

    monkeypatch.setattr(pipeline, "get_qdrant_client", qdrant_client)
    monkeypatch.setattr(
        pipeline, "get_multi_source_recommendation_candidates", retrieve
    )
    contexts = []

    async def generate(context, client):
        contexts.append(context)
        return RecommendationExplanationResponse(
            steam_app_id=context.target.steam_app_id,
            game_name=context.target.name,
            explanation="Its exploration may appeal alongside the supplied positive history.",
            matching_features=["Exploration"],
            related_games=[
                {"steam_app_id": game.steam_app_id, "name": game.name}
                for game in context.positive_history
            ],
        )

    monkeypatch.setattr(routes, "generate_recommendation_explanation", generate)
    await authenticate_pg_client(USER)
    async with pg_sessions() as db:
        before = [
            asdict(game) for game in await get_user_recommendations(db, USER, limit=100)
        ]

    baseline = await pg_client.post(PATH, json={"steam_app_id": 100})
    assert baseline.status_code == 200
    assert baseline.headers["cache-control"] == "no-store"
    assert {game["steam_app_id"] for game in baseline.json()["related_games"]} == {
        10,
        20,
    }
    assert all(
        game.steam_app_id not in {30, 40} for game in contexts[-1].positive_history
    )
    assert next(
        game for game in contexts[-1].positive_history if game.steam_app_id == 10
    ).liked
    baseline_signals = contexts[-1].recommendation_signals.model_dump()
    async with pg_sessions() as db:
        after = [
            asdict(game) for game in await get_user_recommendations(db, USER, limit=100)
        ]
    assert after == before  # Context construction has no effect on ranking.

    switched = await pg_client.put(
        f"/users/{USER}/preferences/10", json={"preference": "disliked"}
    )
    assert switched.status_code == 200
    updated = await pg_client.post(PATH, json={"steam_app_id": 100})
    assert updated.status_code == 200
    assert [game["steam_app_id"] for game in updated.json()["related_games"]] == [20]
    assert (
        contexts[-1].recommendation_signals.similarity_score
        != baseline_signals["similarity_score"]
    )

    restored = await pg_client.put(
        f"/users/{USER}/preferences/10", json={"preference": "liked"}
    )
    assert restored.status_code == 200
    assert (await pg_client.post(PATH, json={"steam_app_id": 100})).status_code == 200
    assert contexts[-1].recommendation_signals.model_dump() == baseline_signals

    # An actual different hashed session produces only that owner's history.
    await authenticate_pg_client(OTHER)
    other_response = await pg_client.post(PATH, json={"steam_app_id": 100})
    assert other_response.status_code == 200
    assert [
        game["steam_app_id"] for game in other_response.json()["related_games"]
    ] == [40]
    assert USER not in other_response.text and OTHER not in other_response.text

    async with pg_sessions() as db:
        rows = (await db.execute(select(UserGame))).scalars().all()
        assert {
            (row.steamid64, row.steam_app_id, row.playtime_forever_minutes)
            for row in rows
        } == {(USER, 10, 0), (USER, 20, 1200), (USER, 30, 100000), (OTHER, 40, 500)}
        for identity in [USER, OTHER]:
            assert (await db.get(User, identity)).library_last_synced_at == SYNC_TIME
        preferences = (await db.execute(select(UserGamePreference))).scalars().all()
        assert {
            (row.steamid64, row.steam_app_id, row.preference) for row in preferences
        } == {(USER, 10, "liked"), (USER, 30, "disliked"), (OTHER, 40, "liked")}
    assert clients
    assert all(client.close.await_count == 1 for client in clients)

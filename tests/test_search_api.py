"""FastAPI search request validation and service orchestration."""

from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
from qdrant_client.http.exceptions import ApiException
from qdrant_client.models import Document
from sqlalchemy.exc import SQLAlchemyError

from gamerec.api import search, users
from gamerec.db import get_db
from gamerec.main import app
from gamerec.services.hybrid_search import HybridSearchResult, RankedSearchGame
from gamerec.services.query_embedding_client import EmbeddingServiceUnavailable
from gamerec.services.search_filters import SearchFilters

pytestmark = pytest.mark.asyncio


def search_result(*games):
    return HybridSearchResult([], len(games), frozenset(), frozenset(), list(games))


@pytest.fixture
def services(monkeypatch):
    embedding = AsyncMock(return_value=[0.0] * 384)
    ranking = AsyncMock(
        return_value=search_result(
            RankedSearchGame(108600, "Project Zomboid", 0.5, 0.8, 0.9, 0.605)
        )
    )
    qdrant = Mock(close=AsyncMock())
    monkeypatch.setattr(search, "get_query_embedding", embedding)
    monkeypatch.setattr(search, "hybrid_search_games", ranking)
    monkeypatch.setattr(search, "get_qdrant_client", lambda: qdrant)
    return embedding, ranking, qdrant


@pytest_asyncio.fixture
async def client(monkeypatch, fake_db, services):
    async def override_db():
        yield fake_db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_success_response_schema_and_trimmed_query(client, services, fake_db):
    embedding, ranking, qdrant = services
    response = await client.get(
        "/search/games", params={"query": "  survival crafting  "}
    )

    assert response.status_code == 200
    assert response.json() == {
        "query": "survival crafting",
        "total": 1,
        "limit": 20,
        "games": [
            {
                "steam_app_id": 108600,
                "name": "Project Zomboid",
                "similarity_score": 0.5,
                "popularity_score": 0.8,
                "review_quality": 0.9,
                "hybrid_score": 0.605,
            }
        ],
    }
    embedding.assert_awaited_once_with("survival crafting")
    ranking.assert_awaited_once_with(
        fake_db,
        qdrant,
        [0.0] * 384,
        top_k=20,
        filters=SearchFilters(),
        tag_intent=None,
        prefer_review_quality=False,
        descriptive_query="survival crafting",
    )
    qdrant.close.assert_awaited_once_with()


async def test_cloud_inference_uses_the_existing_ranking_path(
    client, services, fake_db, monkeypatch
):
    embedding, ranking, qdrant = services
    monkeypatch.setattr(search.settings, "query_embedding_provider", "qdrant")
    response = await client.get(
        "/search/games", params={"query": "  survival crafting  "}
    )

    assert response.status_code == 200
    embedding.assert_not_awaited()
    ranking.assert_awaited_once_with(
        fake_db,
        qdrant,
        Document(
            text="survival crafting", model="sentence-transformers/all-minilm-l6-v2"
        ),
        top_k=20,
        filters=SearchFilters(),
        tag_intent=None,
        prefer_review_quality=False,
        descriptive_query="survival crafting",
    )
    qdrant.close.assert_awaited_once_with()


async def test_structured_filters_are_forwarded(client, services, fake_db):
    _, ranking, qdrant = services
    response = await client.get(
        "/search/games",
        params=[
            ("query", "survival crafting"),
            ("limit", "5"),
            ("genres", "Action"),
            ("genres", "RPG"),
            ("categories", "Co-op"),
            ("release_year_from", "2020"),
            ("release_year_to", "2025"),
            ("min_reviews", "500"),
        ],
    )
    assert response.status_code == 200
    ranking.assert_awaited_once_with(
        fake_db,
        qdrant,
        [0.0] * 384,
        top_k=5,
        filters=SearchFilters(
            genres=["Action", "RPG"],
            categories=["Co-op"],
            release_year_from=2020,
            release_year_to=2025,
            min_reviews=500,
        ),
        tag_intent=None,
        prefer_review_quality=False,
        descriptive_query="survival crafting",
    )


@pytest.mark.parametrize(
    ("params", "filters"),
    [
        ({"genres": "Action"}, SearchFilters(genres=["Action"])),
        ({"categories": "Co-op"}, SearchFilters(categories=["Co-op"])),
        (
            {"release_year_from": "2020", "release_year_to": "2025"},
            SearchFilters(release_year_from=2020, release_year_to=2025),
        ),
        ({"min_reviews": "500"}, SearchFilters(min_reviews=500)),
    ],
)
async def test_individual_filters_are_forwarded(
    client, services, fake_db, params, filters
):
    _, ranking, qdrant = services
    response = await client.get("/search/games", params={"query": "games", **params})
    assert response.status_code == 200
    ranking.assert_awaited_once_with(
        fake_db,
        qdrant,
        [0.0] * 384,
        top_k=20,
        filters=filters,
        tag_intent=None,
        prefer_review_quality=False,
        descriptive_query="games",
    )


async def test_response_preserves_ranked_order_for_identical_data(client, services):
    _, ranking, _ = services
    ranking.return_value = search_result(
        RankedSearchGame(10, "First", 0.5, 0.8, 0.9, 0.7),
        RankedSearchGame(20, "Second", 0.7, 0.5, 0.8, 0.6),
        RankedSearchGame(30, "Third", 0.9, 0.2, 0.7, 0.5),
    )
    first = await client.get("/search/games?query=games")
    second = await client.get("/search/games?query=games")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    games = first.json()["games"]
    assert [game["steam_app_id"] for game in games] == [10, 20, 30]
    assert [game["hybrid_score"] for game in games] == sorted(
        (game["hybrid_score"] for game in games), reverse=True
    )


async def test_empty_results_are_successful(client, services):
    _, ranking, qdrant = services
    ranking.return_value = search_result()
    response = await client.get("/search/games?query=unmatched")
    assert response.status_code == 200
    assert response.json() == {
        "query": "unmatched",
        "total": 0,
        "limit": 20,
        "games": [],
    }
    qdrant.close.assert_awaited_once_with()


@pytest.mark.parametrize("exact_title", [False, True])
async def test_explicit_review_preference_preserves_topic_and_exact_titles(
    client, services, fake_db, exact_title
):
    embedding, ranking, _ = services
    fake_db.scalar.return_value = exact_title
    query = "highly rated story rich games"

    response = await client.get(
        "/search/games", params={"query": query, "min_reviews": 500}
    )

    assert response.status_code == 200
    assert response.json()["query"] == query
    embedding.assert_awaited_once_with(query if exact_title else "story rich games")
    assert ranking.await_args.kwargs["prefer_review_quality"] is not exact_title
    assert ranking.await_args.kwargs["descriptive_query"] == (
        None if exact_title else query
    )
    assert ranking.await_args.kwargs["filters"] == SearchFilters(min_reviews=500)


@pytest.mark.parametrize("exact_title", [False, True])
async def test_descriptive_tag_intent_is_guarded_by_exact_title_lookup(
    client, services, fake_db, exact_title
):
    _, ranking, _ = services
    fake_db.scalar.return_value = exact_title
    if not exact_title:
        ranking.return_value = search_result(
            RankedSearchGame(292030, "The Witcher 3", 0, 0.8, 0.9, 0.8, ("Story Rich",))
        )

    response = await client.get("/search/games", params={"query": "story rich games"})

    assert response.status_code == 200
    intent = ranking.await_args.kwargs["tag_intent"]
    if exact_title:
        assert intent is None
        assert "matched_tags" not in response.json()["games"][0]
    else:
        assert intent.tags == ("Story Rich",)
        assert response.json()["games"][0]["matched_tags"] == ["Story Rich"]


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": "games", "limit": "0"},
        {"query": "games", "limit": "101"},
        {"query": "games", "genres": "  "},
        {"query": "games", "categories": ""},
        {"query": "games", "release_year_from": "0"},
        {"query": "games", "release_year_from": "2025", "release_year_to": "2020"},
        {"query": "games", "min_reviews": "-1"},
    ],
)
async def test_invalid_parameters_return_422_without_upstream_calls(
    client, services, params
):
    embedding, ranking, qdrant = services
    response = await client.get("/search/games", params=params)
    assert response.status_code == 422
    embedding.assert_not_awaited()
    ranking.assert_not_awaited()
    qdrant.close.assert_not_awaited()


async def test_embedding_failure_returns_503_without_details(client, services):
    embedding, ranking, qdrant = services
    embedding.side_effect = EmbeddingServiceUnavailable("private upstream details")
    response = await client.get("/search/games?query=survival")
    assert response.status_code == 503
    assert response.json() == {"detail": "Search temporarily unavailable"}
    assert "private upstream details" not in response.text
    ranking.assert_not_awaited()
    qdrant.close.assert_not_awaited()


@pytest.mark.parametrize(
    "error", [ApiException("down"), httpx.ConnectError("down"), SQLAlchemyError("down")]
)
async def test_search_failure_returns_503_and_closes_qdrant(client, services, error):
    _, ranking, qdrant = services
    ranking.side_effect = error
    response = await client.get("/search/games?query=survival")
    assert response.status_code == 503
    assert response.json() == {"detail": "Search temporarily unavailable"}
    qdrant.close.assert_awaited_once_with()


async def test_user_route_fails_closed_when_auth_disabled(client, monkeypatch):
    library = AsyncMock(return_value=None)
    monkeypatch.setattr(users, "get_user_library", library)
    response = await client.get("/users/76561190000000001/library")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "authentication_unavailable"
    library.assert_not_called()


async def test_expansion_only_changes_embedding_input(client, services, fake_db):
    embedding, ranking, _ = services
    fake_db.scalar.return_value = False
    response = await client.get(
        "/search/games",
        params={"query": "  SOULSLIKE with co-op  ", "limit": 10, "genres": "Action"},
    )
    assert response.status_code == 200
    assert response.json()["query"] == "SOULSLIKE with co-op"
    assert response.json()["limit"] == 10
    embedding.assert_awaited_once_with("Souls-like action game with co-op")
    assert ranking.call_args.kwargs["filters"] == SearchFilters(genres=["Action"])
    assert ranking.call_args.kwargs["top_k"] == 10


async def test_catalogue_title_with_genre_word_is_embedded_verbatim(
    client, services, fake_db
):
    embedding, _, _ = services
    fake_db.scalar.return_value = True
    response = await client.get(
        "/search/games", params={"query": "Soulslike Adventure"}
    )
    assert response.status_code == 200
    embedding.assert_awaited_once_with("Soulslike Adventure")

"""Authenticated recommendation-explanation HTTP contracts; external work mocked."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from qdrant_client.http.exceptions import UnexpectedResponse
from sqlalchemy.exc import SQLAlchemyError

from gamerec.api import recommendations
from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.integrations.ollama import (
    OllamaResponseError,
    OllamaTimeoutError,
    OllamaUnavailableError,
)
from gamerec.main import app
from gamerec.schemas.recommendation_explanation import RecommendationExplanationResponse

pytestmark = pytest.mark.asyncio
USER = "76561190000000001"  # Synthetic only.
ORIGIN = "http://localhost:5173"
PATH = "/recommendations/explanations"


@pytest.fixture
def services(monkeypatch):
    context = SimpleNamespace(target=SimpleNamespace(steam_app_id=100))
    builder = AsyncMock(return_value=context)
    output = RecommendationExplanationResponse(
        steam_app_id=100,
        game_name="Stored target",
        explanation="Its exploration may appeal alongside your liked reference.",
        matching_features=["Exploration"],
        related_games=[{"steam_app_id": 10, "name": "Stored reference"}],
    )
    generator = AsyncMock(return_value=output)
    clients = []

    @asynccontextmanager
    async def model_client():
        client = httpx.AsyncClient(
            base_url="http://unused-model:11434",
            transport=httpx.MockTransport(lambda _: httpx.Response(500)),
        )
        clients.append(client)
        async with client:
            yield client

    monkeypatch.setattr(
        recommendations, "get_recommendation_explanation_context", builder
    )
    monkeypatch.setattr(
        recommendations, "generate_recommendation_explanation", generator
    )
    monkeypatch.setattr(recommendations, "create_ollama_client", model_client)
    return SimpleNamespace(
        builder=builder, generator=generator, clients=clients, output=output
    )


@pytest_asyncio.fixture
async def client(monkeypatch, fake_db, authenticated_user, services):
    async def override_db():
        yield fake_db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"Origin": ORIGIN},
        cookies={"gamerec_session": "s" * 43},
    ) as client:
        yield client


def assert_private(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


async def test_owner_uses_session_identity_and_preserves_private_schema(
    client, services, fake_db
):
    response = await client.post(PATH, json={"steam_app_id": 100})
    assert response.status_code == 200
    assert response.json() == services.output.model_dump()
    assert USER not in response.text
    assert "score" not in response.text
    services.builder.assert_awaited_once_with(fake_db, USER, 100)
    services.generator.assert_awaited_once_with(
        services.builder.return_value, services.clients[0]
    )
    assert services.clients[0].is_closed
    assert_private(response)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"steam_app_id": 0},
        {"steam_app_id": -1},
        {"steam_app_id": True},
        {"steam_app_id": "100"},
        {"steam_app_id": 100.0},
        {"steam_app_id": None},
        {"steam_app_id": 100, "steamid64": "76561190000000002"},
        {"steam_app_id": 100, "similarity_score": 1},
    ],
)
async def test_invalid_or_cross_account_selector_is_not_accepted(
    client, services, body
):
    response = await client.post(PATH, json=body)
    assert response.status_code == 422
    services.builder.assert_not_awaited()
    services.generator.assert_not_awaited()
    assert_private(response)


@pytest.mark.parametrize("cookie", [None, "malformed", "e" * 43])
async def test_missing_malformed_or_expired_session_rejected(client, services, cookie):
    client.cookies.clear()
    if cookie is not None:
        client.cookies.set("gamerec_session", cookie)
    response = await client.post(PATH, json={"steam_app_id": 100})
    assert response.status_code == 401
    services.builder.assert_not_awaited()
    assert_private(response)


async def test_duplicate_session_cookie_fails_closed(client, services):
    client.cookies.clear()
    response = await client.post(
        PATH,
        json={"steam_app_id": 100},
        headers={"Cookie": f"gamerec_session={'s' * 43}; gamerec_session={'s' * 43}"},
    )
    assert response.status_code == 401
    services.builder.assert_not_awaited()


async def test_disabled_authentication_rejects_endpoint(client, services, monkeypatch):
    monkeypatch.setattr(settings, "auth_enabled", False)
    response = await client.post(PATH, json={"steam_app_id": 100})
    assert response.status_code == 503
    services.builder.assert_not_awaited()
    assert_private(response)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "null"},
        {"Origin": "https://untrusted.test"},
        {"Origin": "https://untrusted.test", "Referer": ORIGIN + "/recommendations"},
        {"Referer": "https://untrusted.test/recommendations"},
    ],
)
async def test_csrf_failures_do_not_retrieve_or_generate(client, services, headers):
    client.headers.pop("Origin", None)
    response = await client.post(PATH, json={"steam_app_id": 100}, headers=headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "csrf_failed"
    services.builder.assert_not_awaited()
    services.generator.assert_not_awaited()
    assert_private(response)


async def test_trusted_referer_fallback(client, services):
    client.headers.pop("Origin")
    response = await client.post(
        PATH,
        json={"steam_app_id": 100},
        headers={"Referer": ORIGIN + "/recommendations"},
    )
    assert response.status_code == 200
    services.builder.assert_awaited_once()


async def test_unavailable_recommendation_is_safe_404_without_model_call(
    client, services
):
    services.builder.return_value = None
    response = await client.post(PATH, json={"steam_app_id": 100})
    assert response.status_code == 404
    assert USER not in response.text
    services.generator.assert_not_awaited()
    assert services.clients == []
    assert_private(response)


@pytest.mark.parametrize(
    "error",
    [
        SQLAlchemyError(f"private SQL: {USER}"),
        httpx.ConnectError(f"private URL: {USER}"),
        OSError(f"private parameters: {USER}"),
        UnexpectedResponse(503, "unavailable", b"private response", httpx.Headers()),
    ],
)
async def test_retrieval_dependency_failures_are_safe(client, services, caplog, error):
    services.builder.side_effect = error
    response = await client.post(PATH, json={"steam_app_id": 100})
    assert response.status_code == 503
    assert USER not in response.text + caplog.text
    assert "private SQL" not in caplog.text
    assert "private URL" not in caplog.text
    services.generator.assert_not_awaited()
    assert_private(response)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (OllamaTimeoutError(f"private: {USER}"), 504),
        (OllamaUnavailableError(f"private: {USER}"), 503),
        (OllamaResponseError(f"private: {USER}"), 502),
    ],
)
async def test_model_failures_close_client_and_preserve_results(
    client, services, error, status, caplog
):
    services.generator.side_effect = error
    response = await client.post(PATH, json={"steam_app_id": 100})
    assert response.status_code == status
    assert services.clients[0].is_closed
    assert USER not in response.text + caplog.text
    assert_private(response)


async def test_ordinary_recommendations_never_call_explanation_services(
    client, services, monkeypatch
):
    ranker = AsyncMock(return_value=[])
    monkeypatch.setattr(recommendations, "get_user_recommendations", ranker)
    response = await client.post("/recommendations", json={"steamid64": USER})
    assert response.status_code == 200
    services.builder.assert_not_awaited()
    services.generator.assert_not_awaited()
    assert services.clients == []


async def test_cancellation_propagates_and_closes_model_client(
    services, authenticated_user, fake_db
):
    import asyncio

    from starlette.requests import Request

    from gamerec.schemas.recommendation_explanation import (
        RecommendationExplanationRequest,
    )

    services.generator.side_effect = asyncio.CancelledError()
    request = Request({"type": "http", "headers": [(b"origin", ORIGIN.encode())]})
    with pytest.raises(asyncio.CancelledError):
        await recommendations.explain_recommendation(
            RecommendationExplanationRequest(steam_app_id=100),
            request,
            fake_db,
            authenticated_user,
        )
    assert services.clients[0].is_closed

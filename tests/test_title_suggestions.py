"""Public API boundaries; actual SQL matching is exercised in isolated PostgreSQL."""

from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.exc import SQLAlchemyError

from gamerec.api import search
from gamerec.db import get_db
from gamerec.main import app
from gamerec.services.title_suggestions import (
    eligible_title_query,
    get_title_suggestions,
    title_suggestions_statement,
)


@pytest.mark.parametrize("query", ["", " ", "ab", "a b", "___", "!!!", "F.E.A.R."])
def test_nonindexable_input_is_ineligible(query):
    assert not eligible_title_query(query)


@pytest.mark.parametrize("query", ["abc", "  ELDEN  ", "école", "日本語", "abc_%"])
def test_three_alphanumeric_run_is_eligible(query):
    assert eligible_title_query(query)


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["", "ab", "  ", "a b", "!!!"])
async def test_empty_or_short_query_does_no_database_io(fake_db, query):
    assert await get_title_suggestions(fake_db, query) == []
    fake_db.execute.assert_not_awaited()


@pytest.mark.parametrize("limit", [0, -1, 9, True, 1.5])
def test_invalid_service_limit_is_rejected(limit):
    with pytest.raises(ValueError):
        title_suggestions_statement("elden", limit)


@pytest_asyncio.fixture
async def client(monkeypatch, fake_db):
    async def override_db():
        yield fake_db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.mark.asyncio
async def test_anonymous_api_is_minimal_and_skips_semantic_dependencies(
    client, monkeypatch, fake_db
):
    reader = AsyncMock(
        return_value=[{"steam_app_id": 1091500, "name": "Cyberpunk 2077"}]
    )
    embedding, ranker, qdrant = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(search, "get_title_suggestions", reader)
    monkeypatch.setattr(search, "get_query_embedding", embedding)
    monkeypatch.setattr(search, "hybrid_search_games", ranker)
    monkeypatch.setattr(search, "get_qdrant_client", qdrant)
    response = await client.get(
        "/search/games/suggest", params={"q": "Cyber", "limit": 5}
    )
    assert response.status_code == 200
    assert response.json() == {
        "suggestions": [{"steam_app_id": 1091500, "name": "Cyberpunk 2077"}]
    }
    reader.assert_awaited_once_with(fake_db, "Cyber", 5)
    embedding.assert_not_called()
    ranker.assert_not_called()
    qdrant.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 9}, {"limit": "bad"}, {"limit": 1.5}, {"q": "x" * 501}],
)
async def test_invalid_api_inputs_return_422_without_query(client, fake_db, params):
    response = await client.get("/search/games/suggest", params=params)
    assert response.status_code == 422
    fake_db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_query_returns_empty_without_io(client, fake_db):
    response = await client.get("/search/games/suggest")
    assert response.status_code == 200
    assert response.json() == {"suggestions": []}
    fake_db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_storage_failure_is_safe_503(client, monkeypatch, caplog):
    monkeypatch.setattr(
        search,
        "get_title_suggestions",
        AsyncMock(side_effect=SQLAlchemyError("private parameters secret")),
    )
    response = await client.get("/search/games/suggest", params={"q": "elden"})
    assert response.status_code == 503
    assert "private parameters" not in response.text + caplog.text

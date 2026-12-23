"""Request boundaries for the authenticated, session-scoped saved-game API."""

from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.exc import SQLAlchemyError

from gamerec.api import saved_games
from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.main import app

ROOT = "/users/me/saved-games"
ORIGIN = "http://localhost:5173"
COOKIE = {"Cookie": "gamerec_session=" + "s" * 43}
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client(monkeypatch, fake_db, authenticated_user):
    async def override_db():
        yield fake_db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


@pytest.fixture
def storage_calls(monkeypatch):
    methods = {}
    for name in (
        "list_saved_games",
        "get_saved_app_ids",
        "save_game",
        "remove_saved_game",
    ):
        method = AsyncMock(
            side_effect=AssertionError("request must stop before storage")
        )
        monkeypatch.setattr(saved_games, name, method)
        methods[name] = method
    return methods


def assert_private(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", ROOT),
        ("GET", ROOT + "/status?app_ids=20"),
        ("PUT", ROOT + "/20"),
        ("DELETE", ROOT + "/20"),
    ],
)
async def test_every_operation_requires_a_session(client, storage_calls, method, path):
    response = await client.request(method, path, headers={"Origin": ORIGIN})
    assert response.status_code == 401
    assert_private(response)
    assert all(not call.called for call in storage_calls.values())


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize("origin", [None, "null", "https://untrusted.invalid"])
async def test_writes_reject_untrusted_origins(client, storage_calls, method, origin):
    headers = COOKIE | ({"Origin": origin} if origin is not None else {})
    response = await client.request(method, ROOT + "/20", headers=headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "csrf_failed"
    assert_private(response)
    assert all(not call.called for call in storage_calls.values())


@pytest.mark.parametrize(
    ("method", "suffix", "params"),
    [
        ("GET", "", {"limit": 0}),
        ("GET", "", {"limit": 101}),
        ("GET", "", {"offset": -1}),
        ("GET", "/status", {}),
        ("GET", "/status", {"app_ids": [0, 10]}),
        ("GET", "/status", {"app_ids": list(range(1, 102))}),
        ("PUT", "/0", {}),
        ("DELETE", "/2147483648", {}),
    ],
)
async def test_invalid_inputs_skip_storage(
    client, storage_calls, method, suffix, params
):
    response = await client.request(
        method, ROOT + suffix, params=params, headers=COOKIE | {"Origin": ORIGIN}
    )
    assert response.status_code == 422
    assert_private(response)
    assert all(not call.called for call in storage_calls.values())


async def test_auth_disabled_is_private_and_skips_storage(
    client, storage_calls, monkeypatch
):
    monkeypatch.setattr(settings, "auth_enabled", False)
    response = await client.get(ROOT, headers=COOKIE)
    assert response.status_code == 503
    assert_private(response)
    assert all(not call.called for call in storage_calls.values())


async def test_storage_failure_is_safe(client, storage_calls, caplog):
    secret_detail = "synthetic database error details"
    storage_calls["list_saved_games"].side_effect = SQLAlchemyError(secret_detail)
    response = await client.get(ROOT, headers=COOKIE)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "database_unavailable"
    assert secret_detail not in response.text + caplog.text
    assert_private(response)

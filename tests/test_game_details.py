"""Public/private details boundaries; real joins are checked in isolated PostgreSQL."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.exc import SQLAlchemyError

from gamerec.api import auth, games, users
from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.main import app
from gamerec.schemas.game_details import GameDetailsResponse, GameLibraryContextResponse
from gamerec.services.game_details import plain_description

USER = "76561190000000001"
OTHER = "76561190000000002"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (None, None),
        ("   ", None),
        (
            "<p>Explore &amp; craft.</p><p>With friends.</p>",
            "Explore & craft.\nWith friends.",
        ),
        (
            '<script src="https://untrusted.invalid/">secret</script><style>bad</style><b>Safe</b>',
            "Safe",
        ),
        (
            '<img src="https://untrusted.invalid/" onerror="bad()"><a href="javascript:bad()">Play</a>',
            "Play",
        ),
        ("&lt;script&gt;literal&lt;/script&gt;", "<script>literal</script>"),
        ("<div>One<br>two &lt; three</div>", "One\ntwo < three"),
        ("<SCRIPT>bad", None),
    ],
)
def test_description_is_inert_plain_text(source, expected):
    assert plain_description(source) == expected


def test_public_schema_handles_optional_and_unresolved_labels():
    response = GameDetailsResponse(
        steam_app_id=10,
        name="Title",
        genres=[" RPG ", "RPG", "", "#unknown"],
        categories=None,
        developers=None,
        publishers=[" Studio ", "Studio"],
        total_reviews=-1,
        review_score_desc="  ",
    )
    assert response.genres == ["RPG"]
    assert response.categories == []
    assert response.developers == []
    assert response.publishers == ["Studio"]
    assert response.total_reviews is None
    assert response.review_score_desc is None


@pytest_asyncio.fixture
async def client(monkeypatch, fake_db, authenticated_user):
    async def override_db():
        yield fake_db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
def readers(monkeypatch):
    public = AsyncMock(return_value=GameDetailsResponse(steam_app_id=10, name="Title"))
    personal = AsyncMock(
        return_value=GameLibraryContextResponse(
            steam_app_id=10,
            owned=True,
            playtime_forever_minutes=0,
            playtime_2weeks_minutes=0,
            preference="neutral",
            preference_writes_allowed=True,
        )
    )
    monkeypatch.setattr(games, "get_game_details", public)
    monkeypatch.setattr(users, "get_game_library_context", personal)
    return public, personal


def assert_private(response):
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


@pytest.mark.asyncio
async def test_public_details_works_with_auth_disabled_and_no_personal_reads(
    client, readers, monkeypatch, fake_db
):
    monkeypatch.setattr(settings, "auth_enabled", False)
    resolver = AsyncMock(
        side_effect=AssertionError("public details must not authenticate")
    )
    monkeypatch.setattr(auth, "resolve_session_user", resolver)
    response = await client.get("/games/10")
    assert response.status_code == 200
    assert response.json() == {
        "steam_app_id": 10,
        "name": "Title",
        "short_description": None,
        "genres": [],
        "categories": [],
        "release_date": None,
        "developers": [],
        "publishers": [],
        "review_score_desc": None,
        "total_reviews": None,
    }
    readers[0].assert_awaited_once_with(fake_db, 10)
    readers[1].assert_not_called()
    resolver.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("appid", ["0", "-1", "2147483648", "abc", "1.5"])
async def test_public_invalid_app_id_does_no_read(client, readers, appid):
    response = await client.get(f"/games/{appid}")
    assert response.status_code == 422
    readers[0].assert_not_called()


@pytest.mark.asyncio
async def test_public_unknown_game(client, readers):
    readers[0].return_value = None
    response = await client.get("/games/10")
    assert response.status_code == 404
    assert response.json() == {"detail": "Game not found"}


@pytest.mark.asyncio
@pytest.mark.parametrize("private", [False, True])
async def test_storage_errors_do_not_leak_parameters(client, readers, private, caplog):
    readers[private].side_effect = SQLAlchemyError(f"private SQL {USER} secret")
    path = f"/users/{USER}/library/10" if private else "/games/10"
    response = await client.get(path, headers={"Cookie": "gamerec_session=" + "s" * 43})
    assert response.status_code == 503
    assert "private SQL" not in response.text + caplog.text
    assert USER not in response.text + caplog.text
    if private:
        assert_private(response)


@pytest.mark.asyncio
async def test_context_uses_verified_owner_and_private_contract(
    client, readers, fake_db
):
    response = await client.get(
        f"/users/{USER}/library/10", headers={"Cookie": "gamerec_session=" + "s" * 43}
    )
    assert response.status_code == 200
    assert response.json() == {
        "steam_app_id": 10,
        "owned": True,
        "playtime_forever_minutes": 0,
        "playtime_2weeks_minutes": 0,
        "preference": "neutral",
        "preference_writes_allowed": True,
    }
    readers[1].assert_awaited_once_with(fake_db, USER, 10)
    assert USER not in response.text
    assert_private(response)


@pytest.mark.asyncio
async def test_context_other_account_is_denied_before_lookup(client, readers):
    response = await client.get(
        f"/users/{OTHER}/library/10", headers={"Cookie": "gamerec_session=" + "s" * 43}
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "account_forbidden"
    readers[1].assert_not_called()
    assert_private(response)


@pytest.mark.asyncio
@pytest.mark.parametrize("cookie", [None, "bad", "x" * 43])
async def test_context_needs_valid_session(client, readers, cookie):
    response = await client.get(
        f"/users/{USER}/library/10",
        headers={"Cookie": f"gamerec_session={cookie}"} if cookie else {},
    )
    assert response.status_code == 401
    readers[1].assert_not_called()
    assert_private(response)


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", ["abc", "1", "７" * 17])
async def test_context_invalid_identity(client, readers, identity):
    response = await client.get(
        f"/users/{identity}/library/10",
        headers={"Cookie": "gamerec_session=" + "s" * 43},
    )
    assert response.status_code == 422
    readers[1].assert_not_called()
    assert_private(response)


@pytest.mark.asyncio
@pytest.mark.parametrize("appid", ["0", "-1", "2147483648", "abc", "1.5"])
async def test_context_invalid_app_id_is_rejected_before_lookup(client, readers, appid):
    response = await client.get(
        f"/users/{USER}/library/{appid}",
        headers={"Cookie": "gamerec_session=" + "s" * 43},
    )
    assert response.status_code == 422
    readers[1].assert_not_called()
    assert_private(response)


@pytest.mark.asyncio
async def test_context_unknown_game_and_disabled_auth(client, readers, monkeypatch):
    readers[1].return_value = None
    response = await client.get(
        f"/users/{USER}/library/10", headers={"Cookie": "gamerec_session=" + "s" * 43}
    )
    assert response.status_code == 404
    assert_private(response)
    readers[1].reset_mock()
    monkeypatch.setattr(settings, "auth_enabled", False)
    assert (await client.get(f"/users/{USER}/library/10")).status_code == 503
    readers[1].assert_not_called()


@pytest.mark.asyncio
async def test_cancellation_propagates_without_success_response(client, readers):
    readers[0].side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await client.get("/games/10")

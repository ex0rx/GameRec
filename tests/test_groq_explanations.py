import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from gamerec.api import explanations, recommendations
from gamerec.core.config import settings
from gamerec.db import get_db
from gamerec.integrations import groq
from gamerec.integrations.ollama import OllamaTimeoutError
from gamerec.main import app
from gamerec.schemas.explanation import SearchExplanation, SearchExplanationContext
from gamerec.schemas.recommendation_explanation import (
    RecommendationExplanationContext,
    RecommendationExplanationOutput,
)

pytestmark = pytest.mark.asyncio
SYNTHETIC_ACCOUNT = "76561190000000001"
EXPLANATION = {
    "explanation": "Building and exploring can offer a similar challenge.",
    "matching_features": ["Exploration"],
}


@pytest.fixture(autouse=True)
def provider_settings(monkeypatch):
    monkeypatch.setattr(settings, "explanation_provider", "groq")
    monkeypatch.setattr(settings, "groq_max_concurrent_requests", 1)
    monkeypatch.setattr(groq, "_capacity", groq._ProviderCapacity())


def model_response(payload, *, finish_reason="stop", refusal=None):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "finish_reason": finish_reason,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(payload),
                        "refusal": refusal,
                    },
                }
            ]
        },
    )


async def test_search_provider_contract_and_shared_quota(monkeypatch, fake_db, caplog):
    context = SearchExplanationContext(
        steam_app_id=100,
        name="Example game",
        description="Explore and build.",
        search_query=f"Games for {SYNTHETIC_ACCOUNT}",
    )
    monkeypatch.setattr(
        explanations, "get_search_explanation_context", AsyncMock(return_value=context)
    )

    seen = []

    def invoke(request):
        seen.append(request)
        if len(seen) == 1:
            return model_response(EXPLANATION)
        return httpx.Response(429, headers={"Retry-After": "37"}, text="private prompt")

    def provider():
        return httpx.AsyncClient(
            base_url="https://api.groq.com/openai/v1/",
            transport=httpx.MockTransport(invoke),
        )

    async def override_db():
        yield fake_db

    monkeypatch.setattr(explanations, "create_groq_client", provider)
    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        body = {"steam_app_id": 100, "search_query": context.search_query}
        first = await client.post("/explanations/search", json=body)
        limited = await client.post("/explanations/search", json=body)
        cooling = await client.post("/explanations/search", json=body)

    assert first.json() == {
        **EXPLANATION,
        "game_name": "Example game",
        "steam_app_id": 100,
    }
    assert limited.status_code == cooling.status_code == 429
    assert limited.headers["retry-after"] == "37"
    assert 1 <= int(cooling.headers["retry-after"]) <= 37
    assert "private prompt" not in limited.text + caplog.text
    assert len(seen) == 2
    request = seen[0]
    payload = json.loads(request.content)
    assert request.url.path == "/openai/v1/chat/completions"
    assert SYNTHETIC_ACCOUNT.encode() not in request.content
    assert b"[redacted]" in request.content
    assert request.headers.get("cookie") is None
    assert payload["model"] == "openai/gpt-oss-20b"
    assert payload["response_format"]["json_schema"] == {
        "name": "gamerec_explanation",
        "strict": True,
        "schema": SearchExplanation.model_json_schema(),
    }


@pytest.mark.parametrize(
    ("finish_reason", "refusal", "related_ids", "expected"),
    [
        ("stop", None, [101], 200),
        ("stop", None, [900], 502),
        ("length", None, [101], 502),
        ("stop", "private refusal text", [101], 502),
    ],
)
async def test_recommendation_provider_preserves_reference_checks(
    monkeypatch,
    fake_db,
    authenticated_user,
    finish_reason,
    refusal,
    related_ids,
    expected,
):
    context = RecommendationExplanationContext(
        target={"steam_app_id": 100, "name": "Target", "description": "Explore."},
        positive_history=[
            {
                "steam_app_id": 101,
                "name": "Reference",
                "liked": True,
                "playtime_minutes": 60,
                "similarity": 0.7,
            }
        ],
        recommendation_signals={
            key: 0.5
            for key in (
                "similarity_score",
                "popularity_score",
                "review_quality",
                "hybrid_score",
                "affinity_score",
                "recency_score",
            )
        },
    )
    monkeypatch.setattr(
        recommendations,
        "get_recommendation_explanation_context",
        AsyncMock(return_value=context),
    )
    sent = []

    def invoke(request):
        sent.append(json.loads(request.content))
        return model_response(
            {**EXPLANATION, "related_game_ids": related_ids},
            finish_reason=finish_reason,
            refusal=refusal,
        )

    def provider():
        return httpx.AsyncClient(
            base_url="https://api.groq.com/openai/v1/",
            transport=httpx.MockTransport(invoke),
        )

    async def override_db():
        yield fake_db

    monkeypatch.setattr(recommendations, "create_groq_client", provider)
    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Origin": "http://localhost:5173"},
        cookies={"gamerec_session": "s" * 43},
    ) as client:
        response = await client.post(
            "/recommendations/explanations", json={"steam_app_id": 100}
        )
    assert response.status_code == expected
    assert response.headers["cache-control"] == "no-store"
    assert "private refusal text" not in response.text
    assert SYNTHETIC_ACCOUNT not in str(sent)
    assert sent[0]["response_format"]["json_schema"]["schema"] == (
        RecommendationExplanationOutput.model_json_schema()
    )
    if expected == 200:
        assert response.json()["related_games"] == [
            {"steam_app_id": 101, "name": "Reference"}
        ]


async def test_quota_overload_and_timeout_release_generation_slot(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    async def invoke(_):
        started.set()
        await release.wait()
        return model_response(EXPLANATION)

    monkeypatch.setattr(settings, "groq_timeout_seconds", 0.2)
    async with httpx.AsyncClient(
        base_url="https://api.groq.com/openai/v1/",
        transport=httpx.MockTransport(invoke),
    ) as client:
        arguments = (client, [], SearchExplanation.model_json_schema())
        async with asyncio.TaskGroup() as group:

            async def run_slow_request():
                with pytest.raises(OllamaTimeoutError):
                    await groq.chat_with_groq(*arguments)

            group.create_task(run_slow_request())
            await started.wait()
            with pytest.raises(groq.ExplanationCapacityError) as full:
                await groq.chat_with_groq(*arguments)
            assert full.value.retry_after == 1

        release.set()
        assert json.loads(await groq.chat_with_groq(*arguments)) == EXPLANATION

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from qdrant_client import models

from gamerec.scripts import benchmark_search_review_filter as benchmark


@pytest.mark.asyncio
async def test_review_comparison_passes_filter_and_enforces_postgres_snapshot(
    monkeypatch,
):
    check = AsyncMock()
    monkeypatch.setattr(benchmark, "validate_game_collection", check)
    client = SimpleNamespace(
        query_points=AsyncMock(
            return_value=SimpleNamespace(
                points=[SimpleNamespace(id=10), SimpleNamespace(id=20)]
            )
        )
    )
    condition = models.Filter(must=[models.HasIdCondition(has_id=[20, 30])])
    ids, duration = await benchmark.timed_candidates(client, [], {20, 30}, condition)

    assert ids == {20}
    assert duration >= 0
    assert client.query_points.call_args.kwargs["query_filter"] == condition
    check.assert_awaited_once_with(client)
    assert benchmark.coverage(ids, {20, 30})["candidate_recall"] == 0.5
    assert benchmark.coverage(ids, set())["candidate_recall"] is None

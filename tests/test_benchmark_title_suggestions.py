"""HTTP benchmark budgets and errors, without real catalogue or model access."""

import asyncio
from collections import Counter

import httpx
import pytest

from gamerec.scripts.benchmark_title_suggestions import QUERIES, benchmark


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_substring", [False, True])
async def test_benchmark_separates_warmups_bounds_requests_and_reports_errors(
    fail_substring,
):
    calls = Counter()
    active = peak = 0

    async def handle(request):
        nonlocal active, peak
        assert request.url.path == "/search/games/suggest"
        assert request.url.params["limit"] == "8"
        query = request.url.params["q"]
        calls[query] += 1
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0)
            return httpx.Response(
                503 if fail_substring and query == "hunter" else 200,
                json={"suggestions": [{"steam_app_id": 10, "name": "A title"}]},
            )
        finally:
            active -= 1

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://test"
    ) as client:
        report = await benchmark(client)
    assert peak == 2
    assert sum(calls.values()) == 120
    assert all(calls[query] == 24 for _, query in QUERIES)
    assert len(report["cases"]) == 5
    for case in report["cases"]:
        failing = fail_substring and case["query"] == "hunter"
        assert case["requests"] == 20
        assert case["error_count"] == (20 if failing else 0)
        assert case["latency_ms"]["count"] == (0 if failing else 20)
        if not failing:
            assert case["latency_ms"]["median_ms"] >= 0
    assert report["rapid_requests"]["error_count"] == (2 if fail_substring else 0)

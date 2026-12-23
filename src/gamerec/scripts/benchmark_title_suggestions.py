"""Bounded public HTTP autocomplete benchmark with optional real SQL query plans."""

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from gamerec.db import SessionLocal, engine
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.title_suggestions import title_suggestions_statement

QUERIES = (
    ("exact", "Cyberpunk 2077"),
    ("short_prefix", "cyb"),
    ("franchise", "monster hunter"),
    ("substring", "hunter"),
    ("no_match", "zzgamerec_no_title_match_1639"),
)


async def query_plans() -> list[dict]:
    plans = []
    async with SessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        for label, query in QUERIES:
            statement = title_suggestions_statement(query)
            sql = str(
                statement.compile(
                    dialect=postgresql.dialect(paramstyle="named"),
                    compile_kwargs={"literal_binds": True},
                )
            )
            result = (
                await db.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql))
            ).scalar_one()[0]
            plans.append({"case": label, "query": query, "explain": result})
    return plans


async def benchmark(client: httpx.AsyncClient) -> dict:
    records = []
    for label, query in QUERIES:
        for _ in range(2):
            try:
                await client.get(
                    "/search/games/suggest", params={"q": query, "limit": 8}
                )
            except httpx.HTTPError:
                pass
        latencies, errors, suggestions = [], [], []
        for _ in range(20):
            started = time.perf_counter()
            try:
                response = await client.get(
                    "/search/games/suggest", params={"q": query, "limit": 8}
                )
                response.raise_for_status()
                suggestions = response.json()["suggestions"]
                latencies.append((time.perf_counter() - started) * 1000)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                errors.append(type(exc).__name__)
        records.append(
            {
                "case": label,
                "query": query,
                "requests": 20,
                "errors": errors,
                "error_count": len(errors),
                "latency_ms": latency_summary(latencies),
                "suggestions": suggestions,
            }
        )
    # A small rapid-request check, not a load test: two workers, ten total requests.
    semaphore = asyncio.Semaphore(2)

    async def rapid(index):
        async with semaphore:
            try:
                response = await client.get(
                    "/search/games/suggest",
                    params={"q": QUERIES[index % len(QUERIES)][1], "limit": 8},
                )
                return response.status_code
            except httpx.HTTPError:
                return 0

    started = time.perf_counter()
    statuses = await asyncio.gather(*(rapid(index) for index in range(10)))
    return {
        "cases": records,
        "rapid_requests": {
            "requests": 10,
            "concurrency": 2,
            "elapsed_ms": (time.perf_counter() - started) * 1000,
            "error_count": sum(status != 200 for status in statuses),
            "statuses": statuses,
        },
    }


async def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--plans-only", action="store_true")
    parser.add_argument("--include-plans", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "warmups_per_case": 2,
        "measured_requests_per_case": 20,
        "note": "Public title endpoint only; no Qdrant, model or user identity is required.",
    }
    try:
        if not args.plans_only:
            async with httpx.AsyncClient(
                base_url=args.base_url.rstrip("/"), timeout=10, follow_redirects=False
            ) as client:
                report.update(await benchmark(client))
        if args.include_plans or args.plans_only:
            report["query_plans"] = await query_plans()
        output = args.output or Path("benchmark_results/search") / (
            "autocomplete_" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + ".json"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        print(
            json.dumps(
                {
                    "output": str(output),
                    "error_count": sum(
                        case["error_count"] for case in report.get("cases", [])
                    ),
                }
            )
        )
    except Exception as exc:  # noqa: BLE001 -- never print dependency URLs or parameters
        print(json.dumps({"benchmark_error": type(exc).__name__}))
        raise SystemExit(1) from None
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

"""Compare Qdrant review eligibility before versus after candidate retrieval."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter

from qdrant_client import AsyncQdrantClient, models
from sqlalchemy import select, text

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.scripts.diagnose_search_quality import EXAMPLES
from gamerec.scripts.evaluate_search_quality import DEFAULT_DATASET, parse_dataset
from gamerec.services.query_embedding_client import get_query_embedding
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.search_query import prepare_search_query
from gamerec.services.semantic_search import MAX_SEARCH_RESULTS
from gamerec.services.vector_store import validate_game_collection

MODES = ("post_filter", "qdrant_id_filter")
REPEATS = 5
REVIEW_FLOOR = 100


async def timed_candidates(
    client: AsyncQdrantClient,
    embedding: list[float],
    eligible: set[int],
    query_filter: models.Filter | None,
) -> tuple[set[int], float]:
    start = perf_counter()
    await validate_game_collection(client)
    response = await client.query_points(
        collection_name=settings.qdrant_game_collection,
        query=embedding,
        query_filter=query_filter,
        limit=MAX_SEARCH_RESULTS,
        with_payload=["name"],
        with_vectors=False,
    )
    ids = {int(point.id) for point in response.points} & eligible
    return ids, (perf_counter() - start) * 1000


def coverage(candidates: set[int], relevant: set[int]) -> dict:
    return {
        "eligible_candidates": len(candidates),
        "labelled_relevant_hits": len(candidates & relevant),
        "labelled_relevant_total": len(relevant),
        "candidate_recall": len(candidates & relevant) / len(relevant)
        if relevant
        else None,
    }


async def main() -> None:
    cases = {case.query: case for case in parse_dataset(DEFAULT_DATASET.read_bytes())}
    client = get_qdrant_client()
    rows = []
    summary: dict = {}
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            start = perf_counter()
            eligible = set(
                (
                    await db.scalars(
                        select(Game.steam_app_id).where(
                            Game.total_reviews >= REVIEW_FLOOR
                        )
                    )
                ).all()
            )
            condition = models.Filter(
                must=[models.HasIdCondition(has_id=sorted(eligible))]
            )
            setup_ms = (perf_counter() - start) * 1000
            groups: dict[str, list[float]] = {mode: [] for mode in MODES}
            for query, expected in EXAMPLES:
                processed = await prepare_search_query(db, query)
                embedding = await get_query_embedding(processed)
                relevant = {
                    app_id
                    for app_id, grade in cases[query].labels.items()
                    if grade >= 2
                }
                methods: dict[str, dict] = {}
                timings: dict[str, list[float]] = {mode: [] for mode in MODES}
                for repetition in range(REPEATS + 1):
                    order = MODES if repetition % 2 == 0 else MODES[::-1]
                    for mode in order:
                        ids, duration = await timed_candidates(
                            client,
                            embedding,
                            eligible,
                            condition if mode == "qdrant_id_filter" else None,
                        )
                        if repetition:
                            timings[mode].append(duration)
                            if repetition == 1:
                                methods[mode] = {
                                    **coverage(ids, relevant),
                                    "expected_candidates": {
                                        str(app_id): app_id in ids
                                        for _, app_id in expected
                                    },
                                }
                for mode in MODES:
                    methods[mode]["latency_ms"] = latency_summary(timings[mode])
                    groups[mode].extend(timings[mode])
                rows.append(
                    {"query": query, "processed": processed, "methods": methods}
                )
            for mode in MODES:
                stats = [row["methods"][mode] for row in rows]
                summary[mode] = {
                    "mean_eligible_candidates": mean(
                        item["eligible_candidates"] for item in stats
                    ),
                    "macro_candidate_recall": mean(
                        item["candidate_recall"]
                        for item in stats
                        if item["candidate_recall"] is not None
                    ),
                    "latency_ms": latency_summary(groups[mode]),
                }
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()
    now = datetime.now(UTC)
    path = (
        Path("benchmark_results/search")
        / f"phase_b_early_review_{now:%Y%m%dT%H%M%S%fZ}.json"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "queries": rows,
                "summary": summary,
                "configuration": {
                    "collection": settings.qdrant_game_collection,
                    "review_floor": REVIEW_FLOOR,
                    "candidate_limit": MAX_SEARCH_RESULTS,
                    "eligible_allowlist_ids": len(eligible),
                    "allowlist_setup_ms": setup_ms,
                    "warmups_per_query": 1,
                    "repeats_per_query": REPEATS,
                    "timing_scope": "Qdrant validation, search, and ID intersection only",
                    "coverage_scope": "Eligible retrieval against Phase A grades 2 and 3",
                },
            },
            indent=2,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {path}")


if __name__ == "__main__":
    asyncio.run(main())

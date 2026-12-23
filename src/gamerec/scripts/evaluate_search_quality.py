"""Compare the original and expanded search queries on a fixed heuristic benchmark."""

import argparse
import asyncio
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from math import log2
from pathlib import Path
from statistics import mean
from time import perf_counter

from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.services.hybrid_search import HybridSearchResult, hybrid_search_games
from gamerec.services.query_embedding_client import get_query_embedding
from gamerec.services.recommendation_evaluation import latency_summary, unique_ids
from gamerec.services.search_filters import SearchFilters

DEFAULT_DATASET = Path("tests/data/search_quality_phase_a.json")
DEFAULT_OUTPUT = Path("benchmark_results/search")
TOP_K = 20
CANDIDATE_K = 1000
MIN_REVIEWS = 100
MIN_RELEVANCE = 2
METRICS = ("recall_at_20", "ndcg_at_10", "mrr_at_10")
STAGES = ("query_ms", "embedding_ms", "retrieval_ranking_ms", "total_ms")


@dataclass(frozen=True)
class SearchCase:
    query: str
    category: str
    labels: dict[int, int]
    exact_app_id: int | None = None


def parse_dataset(source: bytes) -> list[SearchCase]:
    raw = json.loads(source)
    if not isinstance(raw, list) or not raw:
        raise ValueError("Dataset must be a non-empty list of queries")
    cases: list[SearchCase] = []
    seen: set[str] = set()
    for row in raw:
        if not isinstance(row, dict):
            raise TypeError("Every query must be an object")
        query, category, labels = (
            row.get(key) for key in ("query", "category", "labels")
        )
        if (
            not isinstance(query, str)
            or not query.strip()
            or not isinstance(category, str)
            or not category.strip()
        ):
            raise ValueError("A non-blank query and category are required")
        query = query.strip()
        if query.casefold() in seen:
            raise ValueError(f"Duplicate query: {query}")
        seen.add(query.casefold())
        if not isinstance(labels, dict) or not labels:
            raise ValueError(f"Expected grades for {query}")
        parsed: dict[int, int] = {}
        for app_id, grade in labels.items():
            if (
                not app_id.isascii()
                or not app_id.isdecimal()
                or not 0 < int(app_id) < 2**31
                or str(int(app_id)) != app_id
                or type(grade) is not int
                or not 0 <= grade <= 3
            ):
                raise ValueError(f"Invalid app ID or 0–3 grade for {query}")
            parsed[int(app_id)] = grade
        exact = row.get("exact_app_id")
        if exact is not None and (
            type(exact) is not int or parsed.get(exact, 0) < MIN_RELEVANCE
        ):
            raise ValueError(
                f"Exact-title target requires a grade of at least 2 for {query}"
            )
        cases.append(SearchCase(query, category.strip(), parsed, exact))
    return cases


def score_ranking(case: SearchCase, app_ids: list[int]) -> dict[str, float | None]:
    top = unique_ids(app_ids, TOP_K)
    relevant = {
        app_id for app_id, grade in case.labels.items() if grade >= MIN_RELEVANCE
    }
    gains = [2 ** case.labels.get(app_id, 0) - 1 for app_id in top[:10]]
    ideal = [2**grade - 1 for grade in sorted(case.labels.values(), reverse=True)[:10]]
    dcg = sum(gain / log2(index + 2) for index, gain in enumerate(gains))
    idcg = sum(gain / log2(index + 2) for index, gain in enumerate(ideal))
    reciprocal_rank = None
    if case.exact_app_id is not None:
        reciprocal_rank = next(
            (
                1 / rank
                for rank, app_id in enumerate(top[:10], 1)
                if app_id == case.exact_app_id
            ),
            0.0,
        )
    return {
        "recall_at_20": len(relevant.intersection(top)) / len(relevant)
        if relevant
        else None,
        "ndcg_at_10": dcg / idcg if idcg else None,
        "mrr_at_10": reciprocal_rank,
    }


async def run_once(
    db: AsyncSession, client: AsyncQdrantClient, case: SearchCase, variant: str
) -> tuple[str, HybridSearchResult, dict[str, float]]:
    start = perf_counter()
    processed = case.query.strip()
    if variant == "expanded":
        # The baseline works in the checkout before expansion is implemented.
        from gamerec.services.search_query import prepare_search_query

        processed = await prepare_search_query(db, processed)
    embedded_start = perf_counter()
    embedding = await get_query_embedding(processed)
    retrieved_start = perf_counter()
    result = await hybrid_search_games(
        db,
        client,
        embedding,
        candidate_k=CANDIDATE_K,
        top_k=TOP_K,
        min_total_reviews=MIN_REVIEWS,
        filters=SearchFilters(),
    )
    end = perf_counter()
    return (
        processed,
        result,
        {
            "query_ms": (embedded_start - start) * 1000,
            "embedding_ms": (retrieved_start - embedded_start) * 1000,
            "retrieval_ranking_ms": (end - retrieved_start) * 1000,
            "total_ms": (end - start) * 1000,
        },
    )


def result_details(case: SearchCase, result: HybridSearchResult) -> dict:
    raw_rank = {
        candidate["steam_app_id"]: rank
        for rank, candidate in enumerate(result.raw_candidates, 1)
    }
    final_rank = {game.steam_app_id: rank for rank, game in enumerate(result.ranked, 1)}
    return {
        "metrics": score_ranking(case, list(final_rank)),
        "retrieved_count": result.retrieved_count,
        "eligible_count": result.eligible_count,
        "structured_count": result.structured_count,
        "raw_candidates": result.raw_candidates,
        "eligible_ids": sorted(result.eligible_ids),
        "missing_metadata_ids": sorted(result.missing_metadata_ids),
        "judgments": [
            {
                "steam_app_id": app_id,
                "grade": grade,
                "raw_rank": raw_rank.get(app_id),
                "similarity_score": (
                    result.raw_candidates[raw_rank[app_id] - 1]["score"]
                    if app_id in raw_rank
                    else None
                ),
                "eligible": app_id in result.eligible_ids,
                "final_rank": final_rank.get(app_id),
            }
            for app_id, grade in sorted(case.labels.items())
        ],
        "judged_top_20": len(case.labels.keys() & final_rank.keys()),
        "judged_top_10": sum(app_id in case.labels for app_id in list(final_rank)[:10]),
        "games": [
            {**asdict(game), "heuristic_grade": case.labels.get(game.steam_app_id)}
            for game in result.ranked
        ],
    }


def aggregate(rows: list[dict]) -> dict:
    metrics = {
        key: [row["metrics"][key] for row in rows if row["metrics"][key] is not None]
        for key in METRICS
    }
    judged = sum(row["judged_top_20"] for row in rows)
    returned = sum(len(row["games"]) for row in rows)
    return {
        "queries": len(rows),
        "macro_metrics": {
            key: mean(values) if values else None for key, values in metrics.items()
        },
        "metric_query_counts": {key: len(values) for key, values in metrics.items()},
        "judged_results_top_20": judged,
        "returned_results_top_20": returned,
        "judged_fraction_top_20": judged / returned if returned else None,
        "latency_ms": {
            stage: latency_summary(
                [sample[stage] for row in rows for sample in row["timings"]]
            )
            for stage in STAGES
        },
    }


async def evaluate(
    db: AsyncSession,
    client: AsyncQdrantClient,
    cases: list[SearchCase],
    variant: str,
    *,
    warmups: int,
    repeats: int,
) -> dict:
    rows: list[dict] = []
    for case in cases:
        for _ in range(warmups):
            await run_once(db, client, case, variant)
        timings = []
        details = {}
        for repeat in range(repeats):
            processed, result, timing = await run_once(db, client, case, variant)
            if repeat == 0:
                details = {"processed_query": processed, **result_details(case, result)}
            timings.append(timing)
        rows.append(
            {
                "query": case.query,
                "category": case.category,
                "exact_app_id": case.exact_app_id,
                **details,
                "timings": timings,
                "latency_ms": latency_summary([item["total_ms"] for item in timings]),
            }
        )
    return {
        "aggregate": aggregate(rows),
        "by_category": {
            category: aggregate([row for row in rows if row["category"] == category])
            for category in sorted({row["category"] for row in rows})
        },
        "queries": rows,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("baseline", "expanded"), required=True)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args(argv)
    if args.warmups < 0 or args.repeats < 1:
        parser.error("warmups must be non-negative; repeats must be positive")
    return args


async def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    source = args.dataset.read_bytes()
    cases = parse_dataset(source)
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            result = await evaluate(
                db,
                client,
                cases,
                args.variant,
                warmups=args.warmups,
                repeats=args.repeats,
            )
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()
    config = {
        "variant": args.variant,
        "dataset": str(args.dataset),
        "dataset_sha256": hashlib.sha256(source).hexdigest(),
        "collection": settings.qdrant_game_collection,
        "model_name": settings.embeddings_model_name,
        "model_revision": settings.embeddings_model_revision,
        "dimensions": settings.embeddings_vector_size,
        "candidate_k": CANDIDATE_K,
        "top_k": TOP_K,
        "review_floor": MIN_REVIEWS,
        "explicit_filters": asdict(SearchFilters()),
        "hybrid_weights": {
            "similarity": 0.70,
            "popularity": 0.15,
            "review_quality": 0.15,
        },
        "warmups_per_query": args.warmups,
        "repeats_per_query": args.repeats,
        "latency_scope": "Sequential backend pipeline, excluding external API HTTP and serialization",
        "labels": "Metadata/domain heuristics; incomplete and not independently human reviewed",
        "metric_protocol": {
            "recall_at_20": "Fraction of known heuristic grades >=2 recovered",
            "ndcg_at_10": "Exponential gain (2^grade-1); unjudged results receive zero gain as a proxy",
            "mrr_at_10": "Reciprocal rank of the exact app ID for title queries, zero if absent",
            "query_aggregate": "Macro-mean over applicable queries; zero is included, null is excluded",
        },
        "ranking_sample": "First measured request per query; repeats used for latency",
    }
    now = datetime.now(UTC)
    output = (
        args.output_dir / f"quality_phase_a_{args.variant}_{now:%Y%m%dT%H%M%S%fZ}.json"
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump(
            {"recorded_at_utc": now.isoformat(), "configuration": config, **result},
            handle,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        handle.write("\n")
    print(f"Wrote {output}")


if __name__ == "__main__":
    asyncio.run(main())

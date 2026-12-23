"""Compare production vector search, Phase B hybrid, and query-aware search."""

import argparse
import asyncio
import csv
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.scripts import evaluate_search_quality_phase_b as phase_b
from gamerec.scripts.evaluate_search_quality import (
    CANDIDATE_K,
    DEFAULT_DATASET,
    DEFAULT_OUTPUT,
    MIN_REVIEWS,
    STAGES,
    TOP_K,
    SearchCase,
    parse_dataset,
)
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.search_filters import SearchFilters

METHODS = ("vector", "hybrid", "query_aware")
DEFAULT_SUPPLEMENT = Path("tests/data/search_quality_phase_c.json")
DIAGNOSTIC_QUERIES = phase_b.DIAGNOSTIC_QUERIES | {
    "co-op survival",
    "story driven shooter",
}
COMPONENTS = ("title_ms", "metadata_ms", "semantic_ms", "lexical_ms", "ranking_ms")


def combined_cases(base: bytes, supplement: bytes) -> list[SearchCase]:
    cases = [*parse_dataset(base), *parse_dataset(supplement)]
    if len({case.query.casefold() for case in cases}) != len(cases):
        raise ValueError("Phase C supplement overlaps the base dataset")
    return cases


async def measure(
    db: AsyncSession,
    client: AsyncQdrantClient,
    case: SearchCase,
    method: str,
    human_grades: dict[int, int],
) -> tuple[dict, dict[str, float]]:
    if method in {"vector", "hybrid"}:
        return await phase_b.measure(
            db,
            client,
            case,
            method,
            human_grades,
            diagnostic_queries=DIAGNOSTIC_QUERIES,
        )
    if method != "query_aware":
        raise ValueError("Unknown Phase C benchmark method")

    from gamerec.services.query_aware_search import query_aware_search_games

    result = await query_aware_search_games(
        db, client, case.query, top_k=TOP_K, filters=SearchFilters()
    )
    evidence = phase_b.evidence_details(
        case,
        semantic=result.semantic_candidates,
        lexical=result.lexical_candidates,
        eligible_ids=result.eligible_ids,
        ranked=result.ranked,
        human_grades=human_grades,
        additional_sources={
            "title": result.title_candidates,
            "metadata": result.metadata_candidates,
        },
        diagnostic_queries=DIAGNOSTIC_QUERIES,
    )
    return {
        "route": result.route,
        "processed_query": result.processed_query,
        **evidence,
    }, result.timings


def summarize(rows: list[dict]) -> dict:
    summary = phase_b.summarize(rows)
    for name in COMPONENTS:
        values = [
            sample[name]
            for row in rows
            for sample in row["timings"]
            if sample.get(name, 0) > 0
        ]
        if values:
            summary["latency_ms"][name] = latency_summary(values)
    return summary


def describe_method(rows: list[dict]) -> dict:
    return {
        "aggregate": summarize(rows),
        "diagnostic_subset": summarize(
            [row for row in rows if row["query"] in DIAGNOSTIC_QUERIES]
        ),
        "by_category": {
            category: summarize([row for row in rows if row["category"] == category])
            for category in sorted({row["category"] for row in rows})
        },
        "by_route": {
            route: summarize([row for row in rows if row.get("route") == route])
            for route in sorted({row["route"] for row in rows if "route" in row})
        },
        "queries": rows,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--supplement", type=Path, default=DEFAULT_SUPPLEMENT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--human-judgments", type=Path, help="Optional reviewed pool CSV"
    )
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args(argv)
    if args.warmups < 0 or args.repeats < 1:
        parser.error("warmups must be non-negative; repeats must be positive")
    return args


async def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    base, supplement = args.dataset.read_bytes(), args.supplement.read_bytes()
    cases = combined_cases(base, supplement)
    labels = phase_b.load_human_judgments(args.human_judgments, cases)
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            collection = settings.qdrant_game_collection
            points = (await client.count(collection, exact=True)).count
            shooter_evidence = await phase_b.catalogue_fps(db, client)
            results = await phase_b.evaluate(
                db,
                client,
                cases,
                warmups=args.warmups,
                repeats=args.repeats,
                human_labels=labels,
                methods=METHODS,
                measure_method=measure,
            )
            pool = await phase_b.review_rows(
                db, phase_b.pooled_results(results, DIAGNOSTIC_QUERIES), labels
            )
            if (await client.count(collection, exact=True)).count != points:
                raise RuntimeError("Qdrant point count changed during evaluation")
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()

    now = datetime.now(UTC)
    artifact = {
        "recorded_at_utc": now.isoformat(),
        "configuration": {
            "dataset": str(args.dataset),
            "dataset_sha256": hashlib.sha256(base).hexdigest(),
            "supplement": str(args.supplement),
            "supplement_sha256": hashlib.sha256(supplement).hexdigest(),
            "collection": settings.qdrant_game_collection,
            "collection_point_count": points,
            "model_name": settings.embeddings_model_name,
            "model_revision": settings.embeddings_model_revision,
            "top_k": TOP_K,
            "vector_candidate_k": CANDIDATE_K,
            "phase_b_lexical_k": phase_b.LEXICAL_K,
            "review_floor": MIN_REVIEWS,
            "warmups_per_query": args.warmups,
            "repeats_per_query": args.repeats,
            "execution_order": "Rotate and reverse methods across cases and repeats",
            "latency_scope": "Backend pipeline excluding API HTTP and serialization",
            "pipeline_stages": STAGES,
            "component_latency_scope": "Reported for query-aware executed stages (overlaps pipeline totals)",
            "metric_protocol": "Recall uses known grades 2–3; nDCG assigns zero gain to unjudged hits as a proxy; exact-title MRR uses the specified app ID",
            "heuristic_judgment_provenance": "Frozen Phase A grades and a separate catalogue/domain-based Phase C supplement",
            "human_judgment_source": str(args.human_judgments)
            if args.human_judgments
            else None,
            "human_judgment_sha256": hashlib.sha256(
                args.human_judgments.read_bytes()
            ).hexdigest()
            if args.human_judgments
            else None,
            "human_judgment_count": sum(map(len, labels.values())),
            "pooled_review_rows": len(pool),
        },
        "fps_catalogue": shooter_evidence,
        "methods": {method: describe_method(rows) for method, rows in results.items()},
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    report = args.output_dir / f"quality_phase_c_comparison_{stamp}.json"
    with report.open("x", encoding="utf-8") as handle:
        json.dump(artifact, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    review = args.output_dir / f"quality_phase_c_review_pool_{stamp}.csv"
    with review.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=phase_b.REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(pool)
    print(f"Wrote {report}\nWrote {review}")


if __name__ == "__main__":
    asyncio.run(main())

"""Compare vector, lexical, and experimental hybrid search on one snapshot."""

import argparse
import asyncio
import csv
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Literal

from qdrant_client import AsyncQdrantClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.scripts.diagnose_search_quality import EXAMPLES, FPS_GAMES
from gamerec.scripts.evaluate_search_quality import (
    CANDIDATE_K,
    DEFAULT_DATASET,
    DEFAULT_OUTPUT,
    MIN_RELEVANCE,
    MIN_REVIEWS,
    TOP_K,
    SearchCase,
    aggregate,
    parse_dataset,
    run_once,
    score_ranking,
)
from gamerec.services.hybrid_search import RankedSearchGame
from gamerec.services.query_embedding_client import get_query_embedding
from gamerec.services.search_filters import SearchFilters
from gamerec.services.search_query import prepare_search_query
from gamerec.services.vector_store import SimilarGame

Method = Literal["vector", "lexical", "hybrid"]
METHODS: tuple[Method, ...] = ("vector", "lexical", "hybrid")
LEXICAL_K = 200
DIAGNOSTIC_QUERIES = frozenset(query for query, _ in EXAMPLES)
SHOOTER_IDS = tuple(app_id for _, app_id in FPS_GAMES)
REVIEW_FIELDS = (
    "query",
    "steam_app_id",
    "name",
    "description",
    "genres",
    "categories",
    "human_grade",
)


def load_human_judgments(
    path: Path | None, cases: list[SearchCase]
) -> dict[str, dict[int, int]]:
    """Accept only deliberate 0–3 grades; blank rows are still unjudged."""
    if path is None:
        return {}
    valid_queries = {case.query for case in cases}
    labels: dict[str, dict[int, int]] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not {"query", "steam_app_id", "human_grade"}.issubset(
            reader.fieldnames or []
        ):
            raise ValueError(
                "Review CSV needs query, steam_app_id and human_grade columns"
            )
        for row in reader:
            grade = (row.get("human_grade") or "").strip()
            if not grade:
                continue
            query = row["query"]
            app_id = row["steam_app_id"]
            if (
                query not in valid_queries
                or grade not in ("0", "1", "2", "3")
                or not app_id
                or not app_id.isascii()
                or not app_id.isdecimal()
                or not 0 < int(app_id) < 2**31
            ):
                raise ValueError("Invalid query, app ID or grade in review CSV")
            rated = labels.setdefault(query, {})
            if int(app_id) in rated:
                raise ValueError("Duplicate reviewed app ID for query")
            rated[int(app_id)] = int(grade)
    return labels


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def evidence_details(
    case: SearchCase,
    *,
    semantic: list[SimilarGame],
    lexical: list[SimilarGame],
    eligible_ids: Iterable[int],
    ranked: list[RankedSearchGame],
    human_grades: dict[int, int],
    additional_sources: Mapping[str, list[SimilarGame]] | None = None,
    diagnostic_queries: frozenset[str] = DIAGNOSTIC_QUERIES,
) -> dict:
    semantic_ranks = {
        row["steam_app_id"]: (i, row["score"]) for i, row in enumerate(semantic, 1)
    }
    lexical_ranks = {
        row["steam_app_id"]: (i, row["score"]) for i, row in enumerate(lexical, 1)
    }
    eligible = set(eligible_ids)
    extra_ranks = {
        source: {
            row["steam_app_id"]: (i, row["score"])
            for i, row in enumerate(candidates, 1)
        }
        for source, candidates in (additional_sources or {}).items()
    }
    raw = semantic_ranks.keys() | lexical_ranks.keys()
    for ranks in extra_ranks.values():
        raw.update(ranks)
    final_ranks = {game.steam_app_id: i for i, game in enumerate(ranked, 1)}
    relevant = {
        app_id for app_id, grade in case.labels.items() if grade >= MIN_RELEVANCE
    }
    human_case = replace(case, labels=human_grades, exact_app_id=None)

    def positions(app_id: int) -> dict:
        semantic_rank, semantic_score = semantic_ranks.get(app_id, (None, None))
        lexical_rank, lexical_score = lexical_ranks.get(app_id, (None, None))
        position = {
            "semantic_rank": semantic_rank,
            "semantic_score": semantic_score,
            "lexical_rank": lexical_rank,
            "lexical_score": lexical_score,
            "retrieved": app_id in raw,
            "eligible": app_id in eligible,
            "final_rank": final_ranks.get(app_id),
        }
        for source, ranks in extra_ranks.items():
            position[f"{source}_rank"], position[f"{source}_score"] = ranks.get(
                app_id, (None, None)
            )
        return position

    return {
        "metrics": score_ranking(case, list(final_ranks)),
        "human_metrics": score_ranking(human_case, list(final_ranks)),
        "human_judged_top_10": sum(
            app_id in human_grades for app_id in list(final_ranks)[:10]
        ),
        "human_judged_top_20": len(human_grades.keys() & final_ranks.keys()),
        "judged_top_10": sum(
            app_id in case.labels for app_id in list(final_ranks)[:10]
        ),
        "judged_top_20": len(case.labels.keys() & final_ranks.keys()),
        "retrieval": {
            "semantic_count": len(semantic_ranks),
            "lexical_count": len(lexical_ranks),
            "union_count": len(raw),
            "eligible_count": len(eligible),
            **{f"{source}_count": len(ranks) for source, ranks in extra_ranks.items()},
            "known_relevant_count": len(relevant),
            "raw_labelled_coverage": ratio(len(relevant & raw), len(relevant)),
            "eligible_labelled_coverage": ratio(
                len(relevant & eligible), len(relevant)
            ),
        },
        "labelled_candidates": {
            str(app_id): {"heuristic_grade": grade, **positions(app_id)}
            for app_id, grade in sorted(case.labels.items())
        },
        "fps_examples": {str(app_id): positions(app_id) for app_id in SHOOTER_IDS}
        if case.query in diagnostic_queries
        else {},
        "games": [
            {
                **asdict(game),
                "heuristic_grade": case.labels.get(game.steam_app_id),
                "human_grade": human_grades.get(game.steam_app_id),
            }
            for game in ranked
        ],
    }


async def measure(
    db: AsyncSession,
    client: AsyncQdrantClient,
    case: SearchCase,
    method: Method,
    human_grades: dict[int, int],
    *,
    diagnostic_queries: frozenset[str] = DIAGNOSTIC_QUERIES,
) -> tuple[dict, dict[str, float]]:
    if method == "vector":
        processed, vector, timing = await run_once(db, client, case, "expanded")
        evidence = evidence_details(
            case,
            semantic=vector.raw_candidates,
            lexical=[],
            eligible_ids=vector.eligible_ids,
            ranked=vector.ranked,
            human_grades=human_grades,
            diagnostic_queries=diagnostic_queries,
        )
        return {"processed_query": processed, **evidence}, timing
    # Optional prototype is never imported by production and the Phase A CLI still works alone.
    from gamerec.services.experimental_search import (
        experimental_search_games,
        lexical_query_text,
    )

    started = perf_counter()
    processed = (
        await prepare_search_query(db, case.query) if method == "hybrid" else None
    )
    prepared = perf_counter()
    embedding = await get_query_embedding(processed) if processed is not None else None
    embedded = perf_counter()
    result = await experimental_search_games(
        db,
        client,
        case.query,
        embedding,
        mode=method,
        top_k=TOP_K,
        candidate_k=CANDIDATE_K,
        lexical_k=LEXICAL_K,
        filters=SearchFilters(),
    )
    finished = perf_counter()
    evidence = evidence_details(
        case,
        semantic=result.semantic_candidates,
        lexical=result.lexical_candidates,
        eligible_ids=result.eligible_ids,
        ranked=result.ranked,
        human_grades=human_grades,
        diagnostic_queries=diagnostic_queries,
    )
    return {
        "processed_query": processed,
        "lexical_query": lexical_query_text(case.query),
        **evidence,
    }, {
        "query_ms": (prepared - started) * 1000,
        "embedding_ms": (embedded - prepared) * 1000,
        "retrieval_ranking_ms": (finished - embedded) * 1000,
        "total_ms": (finished - started) * 1000,
    }


async def evaluate(
    db: AsyncSession,
    client: AsyncQdrantClient,
    cases: list[SearchCase],
    *,
    warmups: int,
    repeats: int,
    human_labels: dict[str, dict[int, int]],
    methods: Sequence[str] = METHODS,
    measure_method: Callable[..., Awaitable[tuple[dict, dict[str, float]]]]
    | None = None,
) -> dict[str, list[dict]]:
    measure_one = measure if measure_method is None else measure_method
    output: dict[str, list[dict]] = {method: [] for method in methods}
    for case_idx, case in enumerate(cases):
        first: dict[str, dict] = {}
        timings: dict[str, list[dict[str, float]]] = {method: [] for method in methods}
        for repeat in range(warmups + repeats):
            # Rotate first position and reverse the order every three rounds.
            rotation = (case_idx + repeat) % len(methods)
            order = methods[rotation:] + methods[:rotation]
            if (case_idx + repeat) // len(methods) % 2:
                order = order[::-1]
            for method in order:
                row, timing = await measure_one(
                    db, client, case, method, human_labels.get(case.query, {})
                )
                if repeat >= warmups:
                    first.setdefault(method, row)
                    timings[method].append(timing)
        for method in methods:
            output[method].append(
                {
                    "query": case.query,
                    "category": case.category,
                    "exact_app_id": case.exact_app_id,
                    **first[method],
                    "timings": timings[method],
                }
            )
    return output


def summarize(rows: list[dict]) -> dict:
    result = aggregate(rows)
    for coverage in ("raw_labelled_coverage", "eligible_labelled_coverage"):
        values = [
            row["retrieval"][coverage]
            for row in rows
            if row["retrieval"][coverage] is not None
        ]
        result[coverage] = mean(values) if values else None
    labels = sum(row["human_judged_top_20"] for row in rows)
    result["human_judged_results_top_20"] = labels
    result["human_judged_fraction_top_20"] = ratio(
        labels, result["returned_results_top_20"]
    )
    result["human_macro_metrics"] = {}
    result["human_metric_query_counts"] = {}
    for metric in ("recall_at_20", "ndcg_at_10"):
        values = [
            row["human_metrics"][metric]
            for row in rows
            if row["human_metrics"][metric] is not None
        ]
        result["human_macro_metrics"][metric] = mean(values) if values else None
        result["human_metric_query_counts"][metric] = len(values)
    return result


def quantitative_gate(results: dict[str, list[dict]]) -> dict:
    vector_rows, hybrid_rows = results["vector"], results["hybrid"]
    vector = summarize(
        [row for row in vector_rows if row["query"] in DIAGNOSTIC_QUERIES]
    )
    hybrid = summarize(
        [row for row in hybrid_rows if row["query"] in DIAGNOSTIC_QUERIES]
    )
    vector_p95 = summarize(vector_rows)["latency_ms"]["total_ms"]["p95_ms"]
    hybrid_p95 = summarize(hybrid_rows)["latency_ms"]["total_ms"]["p95_ms"]

    def exact_rank(row: dict) -> int:
        return next(
            (
                i
                for i, game in enumerate(row["games"], 1)
                if game["steam_app_id"] == row["exact_app_id"]
            ),
            TOP_K + 1,
        )

    before, after = vector["macro_metrics"], hybrid["macro_metrics"]
    metrics = ("recall_at_20", "ndcg_at_10")
    comparable = all(
        before[key] is not None and after[key] is not None for key in metrics
    )
    coverage_a = vector["eligible_labelled_coverage"]
    coverage_b = hybrid["eligible_labelled_coverage"]
    checks = {
        "eligible_candidate_coverage_increases": (
            coverage_a is not None
            and coverage_b is not None
            and coverage_b > coverage_a
        ),
        "diagnostic_quality_increases_without_regressing_other_metric": (
            comparable
            and any(after[key] > before[key] for key in metrics)
            and all(after[key] >= before[key] for key in metrics)
        ),
        "exact_title_ranks_preserved": all(
            exact_rank(new) <= exact_rank(old)
            for old, new in zip(vector_rows, hybrid_rows, strict=True)
            if old["exact_app_id"] is not None
        )
        and any(row["exact_app_id"] is not None for row in vector_rows),
        "p95_within_25_percent": (
            vector_p95 is not None
            and hybrid_p95 is not None
            and hybrid_p95 <= 1.25 * vector_p95
        ),
    }
    return {
        "checks": checks,
        "passes_quantitative_gate": all(checks.values()),
        "structured_filter_verification": "Separate API and PostgreSQL regression checks required",
        "default_rollout": "Pending human review",
    }


async def catalogue_fps(db: AsyncSession, client: AsyncQdrantClient) -> dict:
    reviews = dict(
        (
            await db.execute(
                select(Game.steam_app_id, Game.total_reviews).where(
                    Game.steam_app_id.in_(SHOOTER_IDS)
                )
            )
        ).all()
    )
    points = await client.retrieve(
        collection_name=settings.qdrant_game_collection,
        ids=list(SHOOTER_IDS),
        with_payload=False,
        with_vectors=False,
    )
    indexed = {point.id for point in points}
    return {
        str(app_id): {
            "name": name,
            "catalogue_present": app_id in reviews,
            "total_reviews": reviews.get(app_id),
            "review_floor_eligible": (reviews.get(app_id) or 0) >= MIN_REVIEWS,
            "indexed": app_id in indexed,
        }
        for name, app_id in FPS_GAMES
    }


def pooled_results(
    results: dict[str, list[dict]], queries: frozenset[str] = DIAGNOSTIC_QUERIES
) -> list[tuple[str, int, str]]:
    # Sort by app ID rather than exposing the retrieval source, rank or heuristic judgement.
    pool = {
        (row["query"], game["steam_app_id"]): game["name"]
        for rows in results.values()
        for row in rows
        if row["query"] in queries
        for game in row["games"][:10]
    }
    return [(query, app_id, name) for (query, app_id), name in sorted(pool.items())]


def csv_text(value: str | None) -> str:
    """Protect catalogue text from spreadsheet formula evaluation."""
    text_value = value or ""
    if text_value.lstrip().startswith(("=", "+", "-", "@")) or text_value.startswith(
        ("\t", "\r", "\n")
    ):
        return "'" + text_value
    return text_value


def label_text(value: object) -> str:
    if not isinstance(value, list):
        return ""
    return ", ".join(item for item in value if isinstance(item, str))


async def review_rows(
    db: AsyncSession,
    pool: list[tuple[str, int, str]],
    human_labels: dict[str, dict[int, int]],
) -> list[dict]:
    if not pool:
        return []
    rows = await db.execute(
        select(
            Game.steam_app_id, Game.short_description, Game.genres, Game.categories
        ).where(Game.steam_app_id.in_({app_id for _, app_id, _ in pool}))
    )
    metadata = {row.steam_app_id: row for row in rows}
    out = []
    for query, app_id, name in pool:
        game = metadata.get(app_id)
        grade = human_labels.get(query, {}).get(app_id)
        out.append(
            {
                "query": csv_text(query),
                "steam_app_id": app_id,
                "name": csv_text(name),
                "description": csv_text(
                    game.short_description if game is not None else None
                ),
                "genres": csv_text(
                    label_text(game.genres) if game is not None else None
                ),
                "categories": csv_text(
                    label_text(game.categories) if game is not None else None
                ),
                "human_grade": grade if grade is not None else "",
            }
        )
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--human-judgments", type=Path)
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
    human_labels = load_human_judgments(args.human_judgments, cases)
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            collection_count = (
                await client.count(settings.qdrant_game_collection, exact=True)
            ).count
            shooters = await catalogue_fps(db, client)
            results = await evaluate(
                db,
                client,
                cases,
                warmups=args.warmups,
                repeats=args.repeats,
                human_labels=human_labels,
            )
            pool = await review_rows(db, pooled_results(results), human_labels)
            final_count = (
                await client.count(settings.qdrant_game_collection, exact=True)
            ).count
            if final_count != collection_count:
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
            "dataset_sha256": hashlib.sha256(source).hexdigest(),
            "collection": settings.qdrant_game_collection,
            "collection_point_count": collection_count,
            "model_name": settings.embeddings_model_name,
            "model_revision": settings.embeddings_model_revision,
            "vector_candidate_k": CANDIDATE_K,
            "lexical_candidate_k": LEXICAL_K,
            "top_k": TOP_K,
            "review_floor": MIN_REVIEWS,
            "explicit_filters": asdict(SearchFilters()),
            "warmups_per_query": args.warmups,
            "repeats_per_query": args.repeats,
            "execution_order": "Rotate and reverse the methods across cases and runs; use unchanged Qdrant data",
            "metrics": "Recall uses grades 2–3; nDCG uses exponential gain with unjudged zero as a proxy; MRR uses exact-title targets",
            "coverage": "Fraction of known grade-2/3 heuristic judgments in the raw/eligible candidate sets",
            "latency_scope": "Sequential backend pipeline, excluding API HTTP and serialization",
            "heuristic_judgment_provenance": "Frozen Phase A incomplete domain- and metadata-informed heuristic grades",
            "human_judgment_provenance": "Supplied review CSV"
            if args.human_judgments
            else None,
            "human_judgment_count": sum(map(len, human_labels.values())),
            "human_judgment_sha256": hashlib.sha256(
                args.human_judgments.read_bytes()
            ).hexdigest()
            if args.human_judgments
            else None,
            "pooled_review_rows": len(pool),
        },
        "fps_catalogue": shooters,
        "quantitative_gate": quantitative_gate(results),
        "methods": {
            method: {
                "aggregate": summarize(rows),
                "diagnostic_subset": summarize(
                    [row for row in rows if row["query"] in DIAGNOSTIC_QUERIES]
                ),
                "by_category": {
                    category: summarize(
                        [row for row in rows if row["category"] == category]
                    )
                    for category in sorted({row["category"] for row in rows})
                },
                "queries": rows,
            }
            for method, rows in results.items()
        },
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    report = args.output_dir / f"quality_phase_b_comparison_{stamp}.json"
    with report.open("x", encoding="utf-8") as handle:
        json.dump(artifact, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    review = args.output_dir / f"quality_phase_b_review_pool_{stamp}.csv"
    with review.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(pool)
    print(f"Wrote {report}\nWrote {review}")


if __name__ == "__main__":
    asyncio.run(main())

"""Compare bounded retrieval changes on disjoint Steam-200k development and test users."""

import argparse
import asyncio
import csv
import json
from collections import Counter
from dataclasses import asdict
from datetime import UTC, date, datetime
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from random import Random
from statistics import mean

from qdrant_client.http import models
from qdrant_client.http.exceptions import ApiException
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.scripts.evaluate_recommendation_quality import (
    retrieve_popular,
    run_strategy,
)
from gamerec.scripts.evaluate_steam200k import (
    DEFAULT_CSV,
    MIN_COHORT,
    audit_and_prepare,
    cohort,
    load_catalogue,
    load_mapping,
)
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.recommendation_quality import (
    holdout_metrics,
    macro_average_metrics,
)
from gamerec.services.steam200k import read_dataset
from gamerec.services.steam200k_retrieval import (
    CANDIDATE_CUTOFFS,
    RetrievalConfig,
    recall_at_candidate_budgets,
    run_variant,
)
from gamerec.services.user_profile import construct_profile_vector

PROTOCOL_VERSION = 1
COHORT_SEED = 6089
HOLDOUT_SEED = 6119
DEVELOPMENT_USERS = 64
TEST_USERS = 96
BOOTSTRAP_REPEATS = 2000
EXACT_PROFILE_CHECKS = 8
POPULAR_HEAD = 200
GATES = {
    "ndcg_at_10_delta": 0.005,
    "coverage_delta": 0.01,
    "max_latency_ratio": 1.15,
    "max_popularity_overlap_increase": 0.15,
    "max_popularity_overlap": 0.50,
    "max_across_user_overlap_increase": 0.05,
    "combined_min_extra_ndcg": 0.002,
}
BASELINE = "original_hybrid"
COMBINED = "deeper_seeds_plus_popularity"


def configs(args) -> dict[str, RetrievalConfig]:
    return {
        "content": RetrievalConfig(seeds=0),
        BASELINE: RetrievalConfig(),
        "wider_profile": RetrievalConfig(profile_limit=args.profile_limit),
        "deeper_seeds": RetrievalConfig(seed_limit=args.seed_limit),
        "popularity_supplement": RetrievalConfig(
            popularity_limit=args.popularity_limit
        ),
        COMBINED: RetrievalConfig(
            seed_limit=args.seed_limit, popularity_limit=args.popularity_limit
        ),
    }


def partition(cases, *, seed: int, development: int, test: int):
    """Shuffle a stable, user-ordered set before cutting disjoint cohorts."""
    if len(cases) < development + test:
        raise ValueError("Requested cohorts exceed the number of eligible users")
    ordered = list(cases)
    Random(seed).shuffle(ordered)
    return {
        "development": ordered[:development],
        "test": ordered[development : development + test],
    }


def overlap(left: set[int], right: set[int]) -> float:
    return len(left & right) / len(left | right) if left or right else 0.0


def summary(samples: list[dict]) -> dict:
    if not samples:
        return {}
    results = {}
    for strategy in samples[0]:
        observed = [sample[strategy] for sample in samples]
        targets: Counter[str] = Counter()
        for item in observed:
            targets.update(item["funnel"].get("targets", {}))
        counts = observed[0]["funnel"].get("counts", {})
        top_tens = [{app_id for app_id, _ in item["top"][:10]} for item in observed]
        results[strategy] = {
            "metrics": macro_average_metrics([item["metrics"] for item in observed]),
            "coverage": mean(item["coverage"] for item in observed),
            "candidate_recall": {
                str(k): mean(item["candidate_recall"][str(k)] for item in observed)
                for k in CANDIDATE_CUTOFFS
            },
            "latency": {
                stage: latency_summary([item["timings"][stage] for item in observed])
                for stage in observed[0]["timings"]
            },
            "target_counts": dict(targets),
            "mean_candidate_counts": {
                name: mean(item["funnel"]["counts"][name] for item in observed)
                for name in counts
            },
            "top10_jaccard_with_popularity": mean(
                overlap(top, {app_id for app_id, _ in row["popularity"]["top"][:10]})
                for top, row in zip(top_tens, samples, strict=True)
            ),
            "mean_inter_user_top10_jaccard": (
                mean(overlap(a, b) for a, b in combinations(top_tens, 2))
                if len(observed) > 1
                else None
            ),
        }
    return results


def paired(samples: list[dict], seed: int) -> dict:
    results = {}
    for strategy in samples[0]:
        if strategy == BASELINE:
            continue
        results[strategy] = {}
        for metric in ("coverage", "ndcg_at_10", "recall_at_20"):

            def value(sample, metric=metric):
                return (
                    sample["coverage"]
                    if metric == "coverage"
                    else sample["metrics"][metric]
                )

            differences = [
                value(row[strategy]) - value(row[BASELINE]) for row in samples
            ]
            random = Random(seed)
            draws = sorted(
                mean(random.choices(differences, k=len(differences)))
                for _ in range(BOOTSTRAP_REPEATS)
            )
            results[strategy][metric] = {
                "delta": mean(differences),
                "ci95": [draws[49], draws[1949]],
                "wins": sum(value > 0 for value in differences),
                "ties": differences.count(0),
                "losses": sum(value < 0 for value in differences),
            }
    return results


def gate_results(candidate: dict, baseline: dict) -> dict[str, bool]:
    total = candidate["latency"]["total_ms"]
    base_time = baseline["latency"]["total_ms"]
    base_metrics = baseline["metrics"]
    return {
        "ndcg": candidate["metrics"]["ndcg_at_10"] - base_metrics["ndcg_at_10"]
        >= GATES["ndcg_at_10_delta"],
        "coverage": candidate["coverage"] - baseline["coverage"]
        >= GATES["coverage_delta"],
        "recall_at_20": candidate["metrics"]["recall_at_20"]
        >= base_metrics["recall_at_20"],
        "median": total["median_ms"]
        <= GATES["max_latency_ratio"] * base_time["median_ms"],
        "p95": total["p95_ms"] <= GATES["max_latency_ratio"] * base_time["p95_ms"],
        "popularity_overlap": candidate["top10_jaccard_with_popularity"]
        <= min(
            GATES["max_popularity_overlap"],
            baseline["top10_jaccard_with_popularity"]
            + GATES["max_popularity_overlap_increase"],
        ),
        "inter_user_overlap": candidate["mean_inter_user_top10_jaccard"]
        <= (
            baseline["mean_inter_user_top10_jaccard"]
            + GATES["max_across_user_overlap_increase"]
        ),
    }


def select_variant(aggregates: dict) -> tuple[str | None, dict]:
    candidates = {
        key: result
        for key, result in aggregates.items()
        if key not in {"popularity", "content", BASELINE}
    }
    gates = {
        key: gate_results(result, aggregates[BASELINE])
        for key, result in candidates.items()
    }
    combined = candidates[COMBINED]["metrics"]["ndcg_at_10"]
    gates[COMBINED]["stronger_than_constituents"] = (
        combined
        - max(
            candidates[name]["metrics"]["ndcg_at_10"]
            for name in ("deeper_seeds", "popularity_supplement")
        )
        >= GATES["combined_min_extra_ndcg"]
    )
    winners = [key for key, checks in gates.items() if all(checks.values())]
    selected = (
        max(winners, key=lambda key: candidates[key]["metrics"]["ndcg_at_10"])
        if winners
        else None
    )
    return selected, gates


async def compare_exact_profile(client, case, approximate: set[int]) -> dict:
    vector = construct_profile_vector(case.training["hybrid"][1])
    response = await client.query_points(
        collection_name=settings.qdrant_game_collection,
        query=vector,
        limit=RetrievalConfig().profile_limit,
        search_params=models.SearchParams(exact=True),
        with_payload=False,
        with_vectors=False,
    )
    exact = {int(point.id) for point in response.points}
    targets = case.split.target_ids
    return {
        "users": 1,
        "targets": len(targets),
        "exact_profile_hits": len(targets & exact),
        "default_profile_hits": len(targets & approximate),
        "exact_only_targets": len(targets & (exact - approximate)),
        "default_only_targets": len(targets & (approximate - exact)),
        "outside_both_profile_pools": len(targets - exact - approximate),
    }


async def evaluate(db, client, cases, variants, as_of, seed, *, check_exact):
    max_budget = max(CANDIDATE_CUTOFFS) + max(
        len(case.split.training_owned_ids) for case in cases
    )
    # The reference popularity order is shared only for diagnostics at equal
    # candidate budgets. Latency of the top-20 baseline uses its own fresh call.
    reference = await retrieve_popular(db, client, frozenset(), limit=max_budget)
    popular_head = {app_id for app_id, _ in reference[:POPULAR_HEAD]}
    samples, examples, exact_checks = [], [], []
    keys = ["popularity", *variants]
    for index, case in enumerate(cases):
        row = {}
        rotate = index % len(keys)
        owned, targets = case.split.training_owned_ids, case.split.target_ids
        for key in keys[rotate:] + keys[:rotate]:
            if key == "popularity":
                ranked, coverage, timing = await run_strategy(
                    db, client, key, [], [], owned, targets, as_of
                )
                ids = [item["steam_app_id"] for item in ranked]
                if owned.intersection(ids):
                    raise ValueError("Training-owned game survived popularity baseline")
                row[key] = {
                    "metrics": holdout_metrics(ids, targets),
                    "coverage": coverage,
                    "candidate_recall": recall_at_candidate_budgets(
                        [app_id for app_id, _ in reference if app_id not in owned],
                        targets,
                    ),
                    "funnel": {},
                    "timings": timing,
                    "top": [(item["steam_app_id"], item["name"]) for item in ranked],
                }
            else:
                row[key], raw_profile = await run_variant(
                    db,
                    client,
                    case,
                    variants[key],
                    as_of,
                    popular_head,
                    content=key == "content",
                )
                if key == BASELINE and check_exact and index < EXACT_PROFILE_CHECKS:
                    exact_checks.append((case, raw_profile))
        # Order report rows independently of the rotated execution order.
        samples.append({key: row[key] for key in keys})
        if index < 5:
            examples.append(
                {
                    "case": index + 1,
                    "library_cohort": cohort(case.library_size),
                    "strategies": {
                        key: [
                            {"name": name, "held_out_hit": app_id in targets}
                            for app_id, name in row[key]["top"][:10]
                        ]
                        for key in keys
                    },
                }
            )
        if (index + 1) % 8 == 0 or index + 1 == len(cases):
            print(f"Evaluated {index + 1}/{len(cases)} users", flush=True)

    exact = Counter()
    for case, raw_profile in exact_checks:
        exact.update(await compare_exact_profile(client, case, raw_profile))
    groups = {}
    for label in ("up to 10", "11–50", "51+"):
        group = [
            row
            for case, row in zip(cases, samples, strict=True)
            if cohort(case.library_size) == label
        ]
        groups[label] = {
            "users": len(group),
            "strategies": summary(group) if len(group) >= MIN_COHORT else None,
        }
    return {
        "users": len(cases),
        "targets": sum(len(case.split.target_ids) for case in cases),
        "strategies": summary(samples),
        "paired_vs_original": paired(samples, seed),
        "library_cohorts": groups,
        "exact_profile_diagnostic": dict(exact),
        "examples": examples,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("development", "test"))
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--development-results", type=Path)
    parser.add_argument("--development-users", type=int, default=DEVELOPMENT_USERS)
    parser.add_argument("--test-users", type=int, default=TEST_USERS)
    parser.add_argument("--cohort-seed", type=int, default=COHORT_SEED)
    parser.add_argument("--seed", type=int, default=HOLDOUT_SEED)
    parser.add_argument("--profile-limit", type=int, default=7500)
    parser.add_argument("--seed-limit", type=int, default=200)
    parser.add_argument("--popularity-limit", type=int, default=50)
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(UTC).date()
    )
    parser.add_argument(
        "--output-dir", type=Path, default=Path("benchmark_results/steam200k")
    )
    args = parser.parse_args(argv)
    if bool(args.development_results) != (args.stage == "test"):
        parser.error(
            "test requires --development-results from its frozen development protocol"
        )
    if min(args.development_users, args.test_users) < 10:
        parser.error("each cohort must have at least ten users")
    if not RetrievalConfig().profile_limit < args.profile_limit <= 10_000:
        parser.error(
            "wider profile limit must exceed the current limit and be at most 10000"
        )
    if (
        not RetrievalConfig().seed_limit < args.seed_limit <= 500
        or not 1 <= args.popularity_limit <= 250
    ):
        parser.error(
            "seed limit must exceed the current limit and be at most 500. Popularity limit must be 1–250"
        )
    args.min_positives, args.holdout_fraction = 5, 0.2
    return args


def production_checks(test: dict, selected: str | None) -> dict:
    if selected is None:
        return {
            "selected": None,
            "enable": False,
            "reason": "No variant cleared development gates",
        }
    strategies = test["strategies"]
    checks = gate_results(strategies[selected], strategies[BASELINE])
    for metric in ("ndcg_at_10", "coverage"):
        checks[f"paired_{metric}"] = (
            test["paired_vs_original"][selected][metric]["ci95"][0] > 0
        )
    return {"selected": selected, "enable": all(checks.values()), "checks": checks}


async def main(args):
    data = read_dataset(args.csv)
    matches = load_mapping(args.mapping, data)
    variants = configs(args)
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            catalogue = await load_catalogue(
                db,
                client,
                sorted(
                    {
                        match.app_id
                        for match in matches.values()
                        if match.app_id is not None
                    }
                ),
            )
            audit, cases = audit_and_prepare(data, matches, catalogue, args)
            cohorts = partition(
                cases,
                seed=args.cohort_seed,
                development=args.development_users,
                test=args.test_users,
            )
            collection = await client.get_collection(settings.qdrant_game_collection)
            protocol = {
                "version": PROTOCOL_VERSION,
                "csv_sha256": data.sha256,
                "mapping_sha256": sha256(args.mapping.read_bytes()).hexdigest(),
                "cohort_seed": args.cohort_seed,
                "holdout_seed": args.seed,
                "cohort_sizes": {key: len(group) for key, group in cohorts.items()},
                "eligible_users": len(cases),
                "reserve_users": len(cases) - sum(map(len, cohorts.values())),
                "min_positives": args.min_positives,
                "holdout_fraction": args.holdout_fraction,
                "as_of": args.as_of.isoformat(),
                "model": settings.embeddings_model_name,
                "model_revision": settings.embeddings_model_revision,
                "collection_name": settings.qdrant_game_collection,
                "collection_config": collection.config.model_dump(mode="json"),
                "postgres_games": await db.scalar(
                    select(func.count()).select_from(Game)
                ),
                "qdrant_points": (
                    await client.count(settings.qdrant_game_collection, exact=True)
                ).count,
                "candidate_cutoffs": list(CANDIDATE_CUTOFFS),
                "popular_head_cutoff": POPULAR_HEAD,
                "gates": GATES,
                "variants": {key: asdict(value) for key, value in variants.items()},
            }
            if args.development_results:
                development = json.loads(
                    args.development_results.read_text(encoding="utf-8")
                )
                if (
                    development["stage"] != "development"
                    or development["protocol"] != protocol
                ):
                    raise ValueError("Development protocol differs from this test run")
                selected, _ = select_variant(development["measurements"]["strategies"])
                if selected != development["decision"]["selected"]:
                    raise ValueError(
                        "Development selection does not match the frozen gates"
                    )
                if selected != COMBINED:
                    variants.pop(COMBINED)
            directory = (
                args.output_dir
                / f"retrieval_{args.stage}_{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}"
            )
            directory.mkdir(parents=True)
            (directory / "protocol.json").write_text(
                json.dumps(protocol, indent=2) + "\n", encoding="utf-8"
            )
            print(f"Frozen protocol: {directory / 'protocol.json'}", flush=True)
            print(
                f"Evaluating {len(cohorts[args.stage])} {args.stage} users", flush=True
            )
            results = await evaluate(
                db,
                client,
                cohorts[args.stage],
                variants,
                args.as_of,
                args.seed,
                check_exact=args.stage == "development",
            )
        if args.stage == "development":
            selected, checks = select_variant(results["strategies"])
            decision = {"selected": selected, "gates": checks}
        else:
            decision = production_checks(results, selected)
        document = {
            "stage": args.stage,
            "protocol": protocol,
            "dataset": data.audit,
            "mapping_audit": audit,
            "measurements": results,
            "decision": decision,
        }
        (directory / "results.json").write_text(
            json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        from gamerec.services.steam200k_retrieval_report import render_report

        (directory / "report.md").write_text(render_report(document), encoding="utf-8")
        print(f"Artifacts: {directory}", flush=True)
        print(f"Decision: {json.dumps(decision)}", flush=True)
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main(parse_args()))
    except (
        ApiException,
        SQLAlchemyError,
        OSError,
        csv.Error,
        ValueError,
        KeyError,
        TypeError,
    ) as error:
        raise SystemExit(
            f"Retrieval evaluation failed ({type(error).__name__})."
        ) from None

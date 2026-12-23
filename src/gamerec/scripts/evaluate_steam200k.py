"""Evaluate GameRec on paired Steam-200k holdouts using a read-only catalogue."""

import argparse
import asyncio
import csv
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from itertools import batched
from pathlib import Path
from platform import machine, python_version, system
from random import Random
from statistics import mean
from time import perf_counter

from qdrant_client import AsyncQdrantClient
from qdrant_client.http.exceptions import ApiException
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.scripts.evaluate_recommendation_quality import (
    LOOKUP_BATCH,
    STAGES,
    milliseconds,
    prepare_training,
    run_strategy,
    usable_vector,
)
from gamerec.services.hybrid_user_recommendation import (
    CandidateRankingMetadata,
    UserGameAffinityMetadata,
    get_candidate_ranking_metadata,
)
from gamerec.services.personalised_recommendation import (
    MIN_TOTAL_REVIEWS,
    PROFILE_CANDIDATE_K,
    SEED_CANDIDATE_K,
    SEED_GAME_COUNT,
)
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.recommendation_quality import (
    MIN_TRAINING_POSITIVES,
    HoldoutSplit,
    holdout_metrics,
    macro_average_metrics,
    split_holdout,
)
from gamerec.services.steam200k import (
    Dataset,
    Interaction,
    TitleMatch,
    map_history,
    match_titles,
    read_dataset,
)
from gamerec.services.steam200k_report import write_outputs
from gamerec.services.user_profile import (
    MIN_PLAYTIME_MINUTES,
    UserGameProfile,
    construct_profile_vector,
    fetch_game_vectors,
)

DEFAULT_CSV = Path("data/evaluation/steam200k/steam-200k.csv")
STRATEGIES = ("popularity", "content", "hybrid")
MAPPING_VERSION = 1
MIN_COHORT = 10
BOOTSTRAP_REPEATS = 2000


@dataclass(frozen=True)
class Catalogue:
    metadata: dict[int, CandidateRankingMetadata]
    vectors: dict[int, list[float]]
    indexed: set[int]
    usable_qdrant_vectors: set[int]

    @property
    def review_eligible(self) -> set[int]:
        return {
            app_id
            for app_id, meta in self.metadata.items()
            if (meta.total_reviews or 0) >= MIN_TOTAL_REVIEWS
        }


@dataclass(frozen=True)
class EvaluationCase:
    library_size: int
    mapped_size: int
    split: HoldoutSplit
    training: dict[str, tuple[list[UserGameAffinityMetadata], list[UserGameProfile]]]


def mapping_document(data: Dataset, matches: dict[str, TitleMatch]) -> dict:
    return {
        "version": MAPPING_VERSION,
        "csv_sha256": data.sha256,
        "titles": {title: asdict(match) for title, match in matches.items()},
    }


def load_mapping(path: Path, data: Dataset) -> dict[str, TitleMatch]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if (
        document["version"] != MAPPING_VERSION
        or document["csv_sha256"] != data.sha256
        or document["titles"].keys() != data.title_rows.keys()
    ):
        raise ValueError(
            "Saved title mapping does not match this CSV or mapping version"
        )
    matches = {}
    for title, row in document["titles"].items():
        ids = tuple(row["app_ids"])
        status = row["status"]
        if (
            status not in {"exact", "normalized", "ambiguous", "unmatched"}
            or any(type(app_id) is not int or app_id <= 0 for app_id in ids)
            or len(set(ids)) != len(ids)
            or (status in {"exact", "normalized"} and len(ids) != 1)
            or (status == "ambiguous" and len(ids) < 2)
            or (status == "unmatched" and ids)
        ):
            raise ValueError("Invalid saved title match")
        matches[title] = TitleMatch(status, ids)
    return matches


async def load_catalogue(
    db: AsyncSession, client: AsyncQdrantClient, app_ids: list[int]
) -> Catalogue:
    metadata = await get_candidate_ranking_metadata(db, app_ids)
    vectors = {
        app_id: vector
        for app_id, vector in (await fetch_game_vectors(db, app_ids) or {}).items()
        if usable_vector(vector)
    }
    indexed: set[int] = set()
    usable_qdrant_vectors: set[int] = set()
    for batch in batched(app_ids, LOOKUP_BATCH):
        points = await client.retrieve(
            collection_name=settings.qdrant_game_collection,
            ids=list(batch),
            with_payload=False,
            with_vectors=True,
        )
        for point in points:
            app_id = int(point.id)
            indexed.add(app_id)
            # The recommender queries the collection's unnamed dense vector.
            if isinstance(point.vector, list) and usable_vector(point.vector):
                usable_qdrant_vectors.add(app_id)
    return Catalogue(metadata, vectors, indexed, usable_qdrant_vectors)


def positive(interaction: Interaction) -> bool:
    return (interaction.minutes or 0) >= MIN_PLAYTIME_MINUTES


def prepare_case(
    library_size: int,
    mapped: dict[int, Interaction],
    catalogue: Catalogue,
    eligible_positives: set[int],
    account_key: str,
    args: argparse.Namespace,
) -> tuple[EvaluationCase | None, str | None]:
    split = split_holdout(
        mapped,
        eligible_positives,
        account_key=account_key,
        seed=args.seed,
        min_positives=args.min_positives,
        holdout_fraction=args.holdout_fraction,
    )
    if split is None:
        return None, "insufficient_eligible_positives"

    # Start with training-owned IDs only, so purchase and play evidence for a
    # held-out title is absent from both affinity metadata and profile seeds.
    history = []
    for app_id in sorted(split.training_owned_ids):
        meta = catalogue.metadata.get(app_id)
        history.append(
            UserGameAffinityMetadata(
                app_id,
                mapped[app_id].minutes,
                None,
                meta.genres if meta else None,
                meta.categories if meta else None,
            )
        )
    training = {
        strategy: prepare_training(
            history, catalogue.vectors, split.training_owned_ids, strategy
        )
        for strategy in ("content", "hybrid")
    }
    if any(
        construct_profile_vector(profiles) is None for _, profiles in training.values()
    ):
        return None, "unusable_training_profile"
    return EvaluationCase(library_size, len(mapped), split, training), None


def audit_and_prepare(
    data: Dataset,
    matches: dict[str, TitleMatch],
    catalogue: Catalogue,
    args: argparse.Namespace,
) -> tuple[dict, list[EvaluationCase]]:
    by_status = {
        status: {
            "titles": 0,
            "csv_rows": 0,
            "user_title_interactions": 0,
            "positive_interactions": 0,
        }
        for status in ("exact", "normalized", "ambiguous", "unmatched")
    }
    examples: dict[str, list[dict]] = {status: [] for status in by_status}
    for title, match in sorted(
        matches.items(), key=lambda pair: (-data.title_rows[pair[0]], pair[0])
    ):
        entry = by_status[match.status]
        entry["titles"] += 1
        entry["csv_rows"] += data.title_rows[title]
        if len(examples[match.status]) < 5:
            examples[match.status].append({"title": title, **asdict(match)})

    reviewed = catalogue.review_eligible
    shared = reviewed & catalogue.vectors.keys() & catalogue.usable_qdrant_vectors
    thresholds = sorted({4, 5, 8, 10, args.min_positives})
    eligibility = {
        limit: dict.fromkeys(("source", "mapped", "common_catalogue"), 0)
        for limit in thresholds
    }
    skipped: Counter[str] = Counter()
    eligible_play_counts: Counter[int] = Counter()
    aliased_interactions = 0
    cases = []
    for account in sorted(data.histories):
        history = data.histories[account]
        for title, item in history.items():
            entry = by_status[matches[title].status]
            entry["user_title_interactions"] += 1
            entry["positive_interactions"] += positive(item)
        mapped = map_history(history, matches)
        aliased_interactions += sum(
            matches[title].app_id is not None for title in history
        ) - len(mapped)
        source_positives = sum(positive(item) for item in history.values())
        mapped_positives = {app_id for app_id, item in mapped.items() if positive(item)}
        eligible_positives = mapped_positives & shared
        eligible_play_counts.update(eligible_positives)
        for minimum, counts in eligibility.items():
            counts["source"] += source_positives >= minimum
            counts["mapped"] += len(mapped_positives) >= minimum
            counts["common_catalogue"] += len(eligible_positives) >= minimum
        case, reason = prepare_case(
            len(history), mapped, catalogue, eligible_positives, account, args
        )
        if case:
            cases.append(case)
        elif reason:
            skipped[reason] += 1

    mapped_app_ids = {
        match.app_id for match in matches.values() if match.app_id is not None
    }
    audit = {
        "match_counts": by_status,
        "match_examples": examples,
        "coverage": {
            "mapped_distinct_app_ids": len(mapped_app_ids),
            "has_catalogue_metadata": len(catalogue.metadata),
            "meets_review_floor": len(reviewed),
            "usable_current_vector": len(catalogue.vectors),
            "qdrant_point": len(catalogue.indexed),
            "usable_qdrant_vector": len(catalogue.usable_qdrant_vectors),
            "common_target_eligible": len(shared),
            "alias_user_interactions_merged": aliased_interactions,
        },
        "eligibility_by_minimum_positives": eligibility,
        "skipped": dict(skipped),
        "eligible_users": len(cases),
        "most_played_eligible_app_ids": [
            app_id
            for app_id, _ in sorted(
                eligible_play_counts.items(), key=lambda pair: (-pair[1], pair[0])
            )[:10]
        ],
    }
    return audit, cases


def cohort(library_size: int) -> str:
    if library_size <= 10:
        return "up to 10"
    if library_size <= 50:
        return "11–50"
    return "51+"


def aggregate(samples: list[dict]) -> dict:
    return {
        strategy: {
            "metrics": macro_average_metrics(
                [sample[strategy]["metrics"] for sample in samples]
            ),
            "candidate_coverage": mean(
                sample[strategy]["coverage"] for sample in samples
            )
            if samples
            else None,
            "latency": {
                stage: latency_summary(
                    [sample[strategy]["timing"][stage] for sample in samples]
                )
                for stage in STAGES
            },
        }
        for strategy in STRATEGIES
    }


def paired_deltas(samples: list[dict], seed: int) -> dict:
    comparisons = {}
    for baseline in ("popularity", "content"):
        differences = [
            sample["hybrid"]["metrics"]["ndcg_at_10"]
            - sample[baseline]["metrics"]["ndcg_at_10"]
            for sample in samples
        ]
        interval = None
        if len(samples) >= MIN_COHORT:
            random = Random(seed)
            draws = sorted(
                mean(random.choices(differences, k=len(differences)))
                for _ in range(BOOTSTRAP_REPEATS)
            )
            interval = [draws[49], draws[1949]]
        comparisons[baseline] = {
            "mean_ndcg_at_10_delta": mean(differences) if differences else None,
            "bootstrap_95_percent_interval": interval,
            "wins": sum(delta > 0 for delta in differences),
            "ties": differences.count(0),
            "losses": sum(delta < 0 for delta in differences),
        }
    return comparisons


async def evaluate_cases(
    db: AsyncSession,
    client: AsyncQdrantClient,
    cases: list[EvaluationCase],
    args: argparse.Namespace,
    as_of: date,
    *,
    most_played_app_ids: frozenset[int] = frozenset(),
) -> dict:
    # A larger run with the same seed has the pilot as a prefix.
    ordered = list(cases)
    Random(args.seed).shuffle(ordered)
    selected = ordered[: args.max_users]
    samples = []
    examples = []
    for index, case in enumerate(selected):
        sample = {}
        recommendations_by_strategy = {}
        # Rotate execution order to spread first-request effects across strategies.
        rotate = index % len(STRATEGIES)
        for strategy in STRATEGIES[rotate:] + STRATEGIES[:rotate]:
            history, profiles = case.training.get(strategy, ([], []))
            ranked, coverage, timings = await run_strategy(
                db,
                client,
                strategy,
                history,
                profiles,
                case.split.training_owned_ids,
                case.split.target_ids,
                as_of,
            )
            ids = [item["steam_app_id"] for item in ranked]
            if case.split.training_owned_ids.intersection(ids):
                raise ValueError("A recommendation included a training-owned game")
            metrics = holdout_metrics(ids, case.split.target_ids)
            sample[strategy] = {
                "metrics": metrics,
                "coverage": coverage,
                "timing": timings,
            }
            if index < 5:
                recommendations_by_strategy[strategy] = [
                    {
                        "name": item["name"],
                        "held_out_hit": item["steam_app_id"] in case.split.target_ids,
                    }
                    for item in ranked[:5]
                ]
        samples.append(sample)
        if recommendations_by_strategy:
            examples.append(
                {"case": index + 1, "recommendations": recommendations_by_strategy}
            )
        if (index + 1) % 25 == 0:
            print(f"Evaluated {index + 1}/{len(selected)} users", flush=True)

    cohorts = {}
    for label in ("up to 10", "11–50", "51+"):
        group = [
            sample
            for case, sample in zip(selected, samples, strict=True)
            if cohort(case.library_size) == label
        ]
        cohorts[label] = {
            "users": len(group),
            "mapped_library_fraction": mean(
                case.mapped_size / case.library_size
                for case in selected
                if cohort(case.library_size) == label
            )
            if group
            else None,
            "strategies": aggregate(group) if len(group) >= MIN_COHORT else None,
        }
    targets = Counter(app_id for case in selected for app_id in case.split.target_ids)
    target_count = targets.total()
    return {
        "evaluated_users": len(selected),
        "held_out_targets": target_count,
        "distinct_target_games": len(targets),
        "targets_in_most_played_10": sum(
            targets[app_id] for app_id in most_played_app_ids
        ),
        "strategies": aggregate(samples),
        "library_size_cohorts": cohorts,
        "paired_hybrid_ndcg_at_10": paired_deltas(samples, args.seed),
        "examples": examples,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument(
        "--mapping",
        type=Path,
        help="Reuse a title mapping from this CSV and catalogue snapshot",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-positives", type=int, default=5)
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    parser.add_argument("--max-users", type=int, default=100)
    parser.add_argument(
        "--as-of", type=date.fromisoformat, default=datetime.now(UTC).date()
    )
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument(
        "--output-dir", type=Path, default=Path("benchmark_results/steam200k")
    )
    args = parser.parse_args(argv)
    if (
        args.min_positives <= MIN_TRAINING_POSITIVES
        or not 0 < args.holdout_fraction < 1
    ):
        parser.error(
            "min-positives must be at least 4 and holdout-fraction must be between 0 and 1"
        )
    if args.max_users <= 0:
        parser.error("max-users must be positive")
    return args


def configuration(data: Dataset, args: argparse.Namespace) -> dict:
    return {
        "csv_sha256": data.sha256,
        "reused_mapping": args.mapping is not None,
        "seed": args.seed,
        "min_positives": args.min_positives,
        "holdout_fraction": args.holdout_fraction,
        "max_users": args.max_users,
        "as_of": args.as_of.isoformat(),
        "min_playtime_minutes": MIN_PLAYTIME_MINUTES,
        "min_reviews": MIN_TOTAL_REVIEWS,
        "min_reported_cohort_size": MIN_COHORT,
        "bootstrap_replicates": BOOTSTRAP_REPEATS,
        "model": settings.embeddings_model_name,
        "model_revision": settings.embeddings_model_revision,
        "qdrant_collection": settings.qdrant_game_collection,
        "profile_candidate_k": PROFILE_CANDIDATE_K,
        "seed_game_count": SEED_GAME_COUNT,
        "seed_candidate_k": SEED_CANDIDATE_K,
        "environment": {
            "python": python_version(),
            "system": system(),
            "architecture": machine(),
        },
    }


async def main(args: argparse.Namespace) -> None:
    if not args.csv.is_file():
        raise SystemExit(
            "Steam-200k CSV not found. Download and unzip with "
            "uvx --with six kaggle datasets download -d tamber/steam-video-games "
            "-p data/evaluation/steam200k --unzip, or download from the Kaggle data card "
            "and pass --csv PATH."
        )
    start = perf_counter()
    dataset = read_dataset(args.csv)
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            if args.mapping:
                matches = load_mapping(args.mapping, dataset)
            else:
                catalogue_rows = await db.execute(select(Game.steam_app_id, Game.name))
                matches = match_titles(dataset.title_rows, catalogue_rows.tuples())
            app_ids = sorted(
                {
                    app_id
                    for match in matches.values()
                    if (app_id := match.app_id) is not None
                }
            )
            catalogue = await load_catalogue(db, client, app_ids)
            audit, cases = audit_and_prepare(dataset, matches, catalogue, args)
            print(f"Eligible users: {len(cases)}/{len(dataset.histories)}", flush=True)
            result = {
                "configuration": configuration(dataset, args),
                "dataset": dataset.audit,
                "mapping_audit": audit,
                "catalogue_snapshot": {
                    "postgres_games": await db.scalar(
                        select(func.count()).select_from(Game)
                    ),
                    "qdrant_points": (
                        await client.count(settings.qdrant_game_collection, exact=True)
                    ).count,
                },
                "shared_setup_ms": milliseconds(start, perf_counter()),
                "evaluation": None
                if args.audit_only
                else await evaluate_cases(
                    db,
                    client,
                    cases,
                    args,
                    args.as_of,
                    most_played_app_ids=frozenset(
                        audit["most_played_eligible_app_ids"]
                    ),
                ),
            }
        write_outputs(args.output_dir, result, mapping_document(dataset, matches))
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
        # Exception details may contain bound IDs or connection information.
        raise SystemExit(
            f"Steam-200k evaluation failed ({type(error).__name__})."
        ) from None

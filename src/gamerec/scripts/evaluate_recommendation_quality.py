"""Run a paired, read-only hold-out evaluation against the stored catalogue."""

import argparse
import asyncio
import platform
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from math import hypot, isfinite
from statistics import mean, median, quantiles
from time import perf_counter

from qdrant_client import AsyncQdrantClient
from qdrant_client.http.exceptions import ApiException
from sqlalchemy import and_, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.models.game_embedding import GameEmbedding
from gamerec.models.user import User
from gamerec.models.user_game import UserGame
from gamerec.models.user_game_preference import UserGamePreference
from gamerec.services.hybrid_user_recommendation import (
    UserGameAffinityMetadata,
    calculate_popularity_scores,
    filter_eligible_candidates,
    get_candidate_ranking_metadata,
    get_total_max_reviews,
    get_user_affinity_metadata,
)
from gamerec.services.personalised_recommendation import (
    MIN_TOTAL_REVIEWS,
    PROFILE_CANDIDATE_K,
    SEED_CANDIDATE_K,
    SEED_GAME_COUNT,
    rank_recommendation_candidates,
)
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.recommendation_quality import (
    holdout_metrics,
    macro_average_metrics,
    split_holdout,
)
from gamerec.services.recommendation_quality_report import write_quality_report
from gamerec.services.user_profile import (
    MIN_PLAYTIME_MINUTES,
    MIN_PROFILE_NORM,
    UserGameProfile,
    construct_profile_vector,
    fetch_game_vectors,
)
from gamerec.services.user_recommendation import (
    get_multi_source_recommendation_candidates,
    select_representative_seed_games,
)

TOP_K = 20
WARM_REPEATS = 3
STRATEGIES = ("popularity", "content", "hybrid", "hybrid_without_preferences")
STAGES = ("preparation_ms", "retrieval_ms", "scoring_ms", "total_ms")
LOOKUP_BATCH = 128


def milliseconds(start: float, end: float) -> float:
    return (end - start) * 1000


def usable_vector(vector: list[float]) -> bool:
    return (
        len(vector) == settings.embeddings_vector_size
        and all(isfinite(value) for value in vector)
        and MIN_PROFILE_NORM < hypot(*vector) < float("inf")
    )


def current_embedding() -> ColumnElement[bool]:
    return and_(
        GameEmbedding.model_name == settings.embeddings_model_name,
        GameEmbedding.model_revision == settings.embeddings_model_revision,
    )


async def indexed_ids(client: AsyncQdrantClient, app_ids: list[int]) -> set[int]:
    found = set()
    for offset in range(0, len(app_ids), LOOKUP_BATCH):
        points = await client.retrieve(
            collection_name=settings.qdrant_game_collection,
            ids=app_ids[offset : offset + LOOKUP_BATCH],
            with_payload=False,
            with_vectors=False,
        )
        found.update(int(point.id) for point in points)
    return found


async def audit_dataset(db: AsyncSession, client: AsyncQdrantClient) -> dict:
    libraries = (
        await db.scalars(
            select(func.count()).select_from(UserGame).group_by(UserGame.steamid64)
        )
    ).all()
    # Include empty libraries in the size distribution across all stored accounts.
    users = await db.scalar(select(func.count()).select_from(User)) or 0
    sizes = sorted([*libraries, *([0] * (users - len(libraries)))])
    quartiles = (
        quantiles(sizes, n=4, method="inclusive") if len(sizes) > 1 else sizes * 3
    )
    preferences = dict(
        (
            await db.execute(
                select(UserGamePreference.preference, func.count()).group_by(
                    UserGamePreference.preference
                )
            )
        ).all()
    )
    return {
        "users": users,
        "users_with_synced_library": await db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.library_last_synced_at.is_not(None))
        ),
        "users_with_nonempty_library": len(libraries),
        "embedded_games": await db.scalar(
            select(func.count()).select_from(GameEmbedding).where(current_embedding())
        ),
        "indexed_points": (
            await client.count(settings.qdrant_game_collection, exact=True)
        ).count,
        "interactions": sum(libraries),
        "library_sizes": {
            "count": len(sizes),
            "min": sizes[0] if sizes else None,
            "p25": quartiles[0] if quartiles else None,
            "median": median(sizes) if sizes else None,
            "p75": quartiles[2] if quartiles else None,
            "max": sizes[-1] if sizes else None,
        },
        "likes": preferences.get("liked", 0),
        "dislikes": preferences.get("disliked", 0),
        "eligible_users": 0,
        "evaluated_users": 0,
        "users_with_training_preferences": 0,
        "holdout_targets": 0,
    }


def prepare_training(
    history: list[UserGameAffinityMetadata],
    vectors: dict[int, list[float]],
    training_owned_ids: frozenset[int],
    strategy: str,
) -> tuple[list[UserGameAffinityMetadata], list[UserGameProfile]]:
    training = [item for item in history if item.steam_app_id in training_owned_ids]
    if strategy != "hybrid":
        training = [replace(item, preference=None) for item in training]
    if strategy == "content":
        training = [
            item
            for item in training
            if (item.playtime_minutes or 0) >= MIN_PLAYTIME_MINUTES
        ]
    profiles = [
        UserGameProfile(
            item.steam_app_id,
            vectors[item.steam_app_id],
            item.playtime_minutes,
            item.preference,
        )
        for item in training
        if item.steam_app_id in vectors
    ]
    return training, profiles


async def retrieve_popular(
    db: AsyncSession,
    client: AsyncQdrantClient,
    owned_ids: frozenset[int],
    *,
    limit: int | None = None,
) -> list[tuple[int, str]]:
    """Take the first eligible top-K in descending review-volume order."""
    if limit is None:
        limit = TOP_K
    statement = (
        select(Game.steam_app_id, Game.name, GameEmbedding.embedding)
        .join(GameEmbedding, GameEmbedding.steam_app_id == Game.steam_app_id)
        .where(
            current_embedding(),
            Game.total_reviews >= MIN_TOTAL_REVIEWS,
            Game.steam_app_id.not_in(owned_ids),
        )
        .order_by(Game.total_reviews.desc(), Game.steam_app_id)
    )
    found: list[tuple[int, str]] = []
    offset = 0
    while len(found) < limit:
        rows = (await db.execute(statement.limit(LOOKUP_BATCH).offset(offset))).all()
        usable = [
            (app_id, name) for app_id, name, vector in rows if usable_vector(vector)
        ]
        indexed = await indexed_ids(client, [app_id for app_id, _ in usable])
        found.extend((app_id, name) for app_id, name in usable if app_id in indexed)
        if len(rows) < LOOKUP_BATCH:
            break
        offset += len(rows)
    return found[:limit]


async def run_strategy(
    db: AsyncSession,
    client: AsyncQdrantClient,
    strategy: str,
    training: list[UserGameAffinityMetadata],
    profiles: list[UserGameProfile],
    owned_ids: frozenset[int],
    targets: frozenset[int],
    as_of: date,
) -> tuple[list[dict], float, dict[str, float]]:
    start = perf_counter()
    if strategy == "popularity":
        prepared = perf_counter()
        popular = await retrieve_popular(db, client, owned_ids)
        retrieved = perf_counter()
        metadata = await get_candidate_ranking_metadata(
            db, [app_id for app_id, _ in popular]
        )
        scores = calculate_popularity_scores(metadata, await get_total_max_reviews(db))
        recommendations = [
            {"steam_app_id": app_id, "name": name, "popularity_score": scores[app_id]}
            for app_id, name in popular
        ]
        # Targets were checked against this strategy's full indexed universe.
        coverage = 1.0
    else:
        vector = construct_profile_vector(profiles)
        if vector is None:
            raise ValueError("Missing usable training profile")
        seeds = (
            []
            if strategy == "content"
            else select_representative_seed_games(profiles, SEED_GAME_COUNT)
        )
        prepared = perf_counter()
        generation = await get_multi_source_recommendation_candidates(
            db,
            client,
            # Explicit seeds keep this call independent of any account history lookup.
            "",
            vector,
            set(owned_ids),
            profile_candidate_k=PROFILE_CANDIDATE_K,
            seed_candidate_k=SEED_CANDIDATE_K,
            seed_games=seeds,
        )
        retrieved = perf_counter()
        if strategy == "content":
            metadata = await get_candidate_ranking_metadata(
                db, [item["steam_app_id"] for item in generation.candidates]
            )
            eligible = filter_eligible_candidates(
                generation.candidates, metadata, min_total_reviews=MIN_TOTAL_REVIEWS
            )
            ranked = sorted(
                eligible, key=lambda item: (-item["score"], item["steam_app_id"])
            )
            recommendations = [
                {
                    "steam_app_id": item["steam_app_id"],
                    "name": item["name"],
                    "similarity_score": item["score"],
                }
                for item in ranked[:TOP_K]
            ]
            candidate_ids = {item["steam_app_id"] for item in eligible}
        else:

            async def load_affinity() -> list[UserGameAffinityMetadata]:
                return training

            ranked_games = await rank_recommendation_candidates(
                db,
                generation.candidates,
                load_affinity_metadata=load_affinity,
                as_of=as_of,
            )
            recommendations = [asdict(item) for item in ranked_games[:TOP_K]]
            candidate_ids = {item.steam_app_id for item in ranked_games}
        coverage = len(targets & candidate_ids) / len(targets)
    end = perf_counter()
    return (
        recommendations,
        coverage,
        {
            "preparation_ms": milliseconds(start, prepared),
            "retrieval_ms": milliseconds(prepared, retrieved),
            "scoring_ms": milliseconds(retrieved, end),
            "total_ms": milliseconds(start, end),
        },
    )


async def evaluate(
    db: AsyncSession, client: AsyncQdrantClient, args: argparse.Namespace, as_of: date
) -> dict:
    start = perf_counter()
    audit = await audit_dataset(db, client)
    account_ids = (
        await db.scalars(select(User.steamid64).order_by(User.steamid64))
    ).all()
    setup_ms = milliseconds(start, perf_counter())
    skipped: Counter[str] = Counter()
    metrics: dict[str, list[dict[str, float]]] = {key: [] for key in STRATEGIES}
    coverage: dict[str, list[float]] = {key: [] for key in STRATEGIES}
    time_samples: dict[str, dict[str, list[dict[str, float]]]] = {
        key: {"first": [], "warm": []} for key in STRATEGIES
    }
    cases = []
    for account_id in account_ids:
        start = perf_counter()
        history = await get_user_affinity_metadata(db, account_id)
        owned = [item.steam_app_id for item in history]
        vectors = {
            app_id: vector
            for app_id, vector in (await fetch_game_vectors(db, owned) or {}).items()
            if usable_vector(vector)
        }
        positives = [
            item.steam_app_id
            for item in history
            if item.steam_app_id in vectors
            and (item.playtime_minutes or 0) >= MIN_PLAYTIME_MINUTES
        ]
        metadata = await get_candidate_ranking_metadata(db, positives)
        target_candidates = [
            app_id
            for app_id in positives
            if app_id in metadata
            and (metadata[app_id].total_reviews or 0) >= MIN_TOTAL_REVIEWS
        ]
        eligible = await indexed_ids(client, target_candidates)
        split = split_holdout(
            owned,
            eligible,
            account_key=account_id,
            seed=args.seed,
            min_positives=args.min_positives,
            holdout_fraction=args.holdout_fraction,
        )
        prepared = (
            {
                strategy: prepare_training(
                    history, vectors, split.training_owned_ids, strategy
                )
                for strategy in STRATEGIES
                if strategy != "popularity"
            }
            if split
            else {}
        )
        usable_profiles = bool(prepared) and all(
            construct_profile_vector(profiles) is not None
            for _, profiles in prepared.values()
        )
        setup_ms += milliseconds(start, perf_counter())
        if split is None:
            skipped["insufficient_eligible_positives"] += 1
            continue
        if not usable_profiles:
            skipped["unusable_training_profile"] += 1
            continue
        audit["eligible_users"] += 1
        if args.max_users is not None and audit["evaluated_users"] >= args.max_users:
            skipped["user_cap"] += 1
            continue
        audit["evaluated_users"] += 1
        audit["holdout_targets"] += len(split.target_ids)
        audit["users_with_training_preferences"] += any(
            item.preference in {"liked", "disliked"} for item in prepared["hybrid"][0]
        )
        examples: dict[str, list[dict]] = {}
        for strategy in STRATEGIES:
            training, profiles = prepared.get(strategy, ([], []))
            for repeat in range(WARM_REPEATS + 1):
                recommendations, candidate_coverage, timings = await run_strategy(
                    db,
                    client,
                    strategy,
                    training,
                    profiles,
                    split.training_owned_ids,
                    split.target_ids,
                    as_of,
                )
                timing_group = "first" if repeat == 0 else "warm"
                time_samples[strategy][timing_group].append(timings)
                if repeat == 0:
                    measured = holdout_metrics(
                        [item["steam_app_id"] for item in recommendations],
                        split.target_ids,
                    )
                    assert measured is not None
                    metrics[strategy].append(measured)
                    coverage[strategy].append(candidate_coverage)
                    if len(cases) < 5 and strategy != "hybrid_without_preferences":
                        examples[strategy] = recommendations[:5]
        if examples:
            cases.append(
                {"case": f"Case {len(cases) + 1}", "recommendations": examples}
            )
    return {
        "configuration": {
            "seed": args.seed,
            "min_positives": args.min_positives,
            "holdout_fraction": args.holdout_fraction,
            "max_users": args.max_users,
            "as_of": as_of.isoformat(),
            "cutoffs": [5, 10, 20],
            "model_name": settings.embeddings_model_name,
            "model_revision": settings.embeddings_model_revision,
            "collection": settings.qdrant_game_collection,
            "warm_repeats": WARM_REPEATS,
            "min_playtime_minutes": MIN_PLAYTIME_MINUTES,
            "min_total_reviews": MIN_TOTAL_REVIEWS,
            "profile_candidate_k": PROFILE_CANDIDATE_K,
            "seed_game_count": SEED_GAME_COUNT,
            "seed_candidate_k": SEED_CANDIDATE_K,
            "vector_size": settings.embeddings_vector_size,
            "environment": {
                "python": platform.python_version(),
                "system": platform.system(),
                "architecture": platform.machine(),
            },
        },
        "audit": audit,
        "skipped": dict(sorted(skipped.items())),
        "shared_setup_ms": setup_ms,
        "strategies": {
            strategy: {
                "metrics": macro_average_metrics(metrics[strategy]),
                "retrieval_coverage": mean(coverage[strategy])
                if coverage[strategy]
                else None,
                "timings": {
                    group: {
                        stage: latency_summary([sample[stage] for sample in samples])
                        for stage in STAGES
                    }
                    for group, samples in time_samples[strategy].items()
                },
            }
            for strategy in STRATEGIES
        },
        "cases": cases,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-positives", type=int, default=5)
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    parser.add_argument("--max-users", type=int)
    args = parser.parse_args(argv)
    if args.min_positives < 4 or not 0 < args.holdout_fraction < 1:
        parser.error(
            "min-positives must be at least 4 and holdout-fraction must be between 0 and 1"
        )
    if args.max_users is not None and args.max_users <= 0:
        parser.error("max-users must be positive")
    return args


async def main(args: argparse.Namespace) -> None:
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            result = await evaluate(db, client, args, datetime.now(UTC).date())
        report_path, json_path = write_quality_report(result)
        print(f"Report: {report_path}\nResults: {json_path}")
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main(parse_args()))
    except (ApiException, SQLAlchemyError, OSError) as error:
        # Exception details can carry bound query parameters or private IDs.
        raise SystemExit(f"Evaluation failed ({type(error).__name__}).") from None

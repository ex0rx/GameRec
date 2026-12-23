"""Read-only audit of catalogue, SQL embedding and Qdrant point coverage."""

import asyncio
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from qdrant_client import AsyncQdrantClient
from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.models.game_embedding import GameEmbedding
from gamerec.models.steam_metadata_failure import SteamMetadataFailure
from gamerec.scripts.diagnose_search_quality import EXAMPLES, FPS_GAMES
from gamerec.services.vector_store import scroll_game_points, validate_game_collection

OUTPUT_DIR = Path("benchmark_results/search")
REVIEW_THRESHOLDS = (0, 100, 1000, 10000)
MAX_BACKFILL_GAMES = 20


def current_embedding() -> ColumnElement[bool]:
    return and_(
        GameEmbedding.steam_app_id == Game.steam_app_id,
        GameEmbedding.model_name == settings.embeddings_model_name,
        GameEmbedding.model_revision == settings.embeddings_model_revision,
    )


def coverage_status(row, point_ids: set[int]) -> str:
    has_point = row.steam_app_id in point_ids
    if row.embedded:
        return "indexed" if has_point else "unsynced_vector"
    if has_point:
        return "orphan_point"
    if row.metadata_available is False:
        return "metadata_unavailable"
    if row.metadata_available is None:
        return "metadata_not_confirmed"
    if not row.has_description:
        return "description_missing"
    return "eligible_unembedded"


async def audit_coverage(db: AsyncSession, client: AsyncQdrantClient) -> dict:
    collection = settings.qdrant_game_collection
    await validate_game_collection(client, collection_name=collection)
    point_ids: set[int] = set()
    offset = None
    while True:
        points, offset = await scroll_game_points(
            client, collection_name=collection, batch_size=2048, offset=offset
        )
        for point in points:
            if not isinstance(point.id, int):
                raise TypeError("Unexpected non-Steam point ID in game collection")
            point_ids.add(point.id)
        if offset is None:
            break

    rows = (
        await db.execute(
            select(
                Game.steam_app_id,
                Game.name,
                Game.total_reviews,
                Game.metadata_available,
                Game.metadata_synced_at,
                func.coalesce(
                    func.length(func.trim(Game.short_description)) > 0, False
                ).label("has_description"),
                GameEmbedding.steam_app_id.is_not(None).label("embedded"),
                SteamMetadataFailure.steam_app_id.is_not(None).label(
                    "metadata_failure"
                ),
            )
            .outerjoin(GameEmbedding, current_embedding())
            .outerjoin(
                SteamMetadataFailure,
                SteamMetadataFailure.steam_app_id == Game.steam_app_id,
            )
        )
    ).all()
    last_embedding = await db.scalar(
        select(func.max(GameEmbedding.created_at)).where(
            GameEmbedding.model_name == settings.embeddings_model_name,
            GameEmbedding.model_revision == settings.embeddings_model_revision,
        )
    )
    by_threshold = {str(floor): Counter() for floor in REVIEW_THRESHOLDS}
    observed = {}
    missing = []
    examples = sorted(
        {app_id for _, app_id in FPS_GAMES}
        | {app_id for _, expected in EXAMPLES for _, app_id in expected}
    )
    for row in rows:
        status = coverage_status(row, point_ids)
        for floor in REVIEW_THRESHOLDS:
            if floor and (row.total_reviews or 0) < floor:
                continue
            counts = by_threshold[str(floor)]
            counts["catalogue_count"] += 1
            counts[status] += 1
            counts["sql_embeddings"] += row.embedded
            counts["qdrant_points"] += row.steam_app_id in point_ids
            counts["recorded_metadata_failures"] += row.metadata_failure
            if status == "eligible_unembedded":
                counts["eligible_unembedded_synced_after_latest_embedding"] += (
                    last_embedding is not None
                    and row.metadata_synced_at is not None
                    and row.metadata_synced_at > last_embedding
                )
        if row.steam_app_id in examples:
            observed[row.steam_app_id] = {
                "steam_app_id": row.steam_app_id,
                "name": row.name,
                "total_reviews": row.total_reviews,
                "metadata_available": row.metadata_available,
                "metadata_synced_at": (
                    row.metadata_synced_at.isoformat()
                    if row.metadata_synced_at
                    else None
                ),
                "description_nonblank": row.has_description,
                "sql_embedding": row.embedded,
                "qdrant_point": row.steam_app_id in point_ids,
                "recorded_metadata_failure": row.metadata_failure,
                "status": status,
            }
        if status == "eligible_unembedded" and (row.total_reviews or 0) >= 100:
            missing.append(row)

    missing.sort(key=lambda row: (-row.total_reviews, row.steam_app_id))
    unknown_points = point_ids - {row.steam_app_id for row in rows}
    diagnostic_metadata = (
        await db.execute(
            select(
                Game.steam_app_id, Game.short_description, Game.genres, Game.categories
            ).where(Game.steam_app_id.in_(examples))
        )
    ).all()
    for row in diagnostic_metadata:
        observed[row.steam_app_id].update(
            description=row.short_description,
            genres=row.genres,
            categories=row.categories,
        )
    return {
        "model_name": settings.embeddings_model_name,
        "model_revision": settings.embeddings_model_revision,
        "collection": collection,
        "latest_current_embedding_created_at": (
            last_embedding.isoformat() if last_embedding else None
        ),
        "qdrant_points_total": len(point_ids),
        "orphan_points_total": by_threshold["0"]["orphan_point"] + len(unknown_points),
        "unknown_catalogue_point_count": len(unknown_points),
        "by_review_threshold": {
            key: dict(counts) for key, counts in by_threshold.items()
        },
        "diagnostic_games": [
            observed.get(
                app_id, {"steam_app_id": app_id, "status": "catalogue_missing"}
            )
            for app_id in examples
        ],
        "suggested_backfill": [
            {
                "steam_app_id": row.steam_app_id,
                "name": row.name,
                "total_reviews": row.total_reviews,
            }
            for row in missing[:MAX_BACKFILL_GAMES]
        ],
    }


def write_artifact(prefix: str, payload: dict) -> Path:
    now = datetime.now(UTC)
    output = OUTPUT_DIR / f"{prefix}_{now:%Y%m%dT%H%M%S%fZ}.json"
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {"created_at": now.isoformat(), **payload}, indent=2, allow_nan=False
        )
        + "\n",
        encoding="utf-8",
    )
    return output


async def main() -> None:
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            audit = await audit_coverage(db, client)
        print(write_artifact("search_coverage", audit))
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

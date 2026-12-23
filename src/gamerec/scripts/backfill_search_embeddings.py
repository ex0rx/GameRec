"""Preview or backfill at most 20 explicitly selected review-eligible games."""

import argparse
import asyncio
from math import isfinite

from qdrant_client import AsyncQdrantClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.models.game import Game
from gamerec.models.game_embedding import GameEmbedding
from gamerec.scripts.audit_search_coverage import (
    MAX_BACKFILL_GAMES,
    current_embedding,
    write_artifact,
)
from gamerec.services.vector_store import (
    get_game_point_payloads,
    upsert_game_points,
    validate_game_collection,
)
from gamerec.services.vector_sync import build_qdrant_points, get_embedding_sync_batch

MIN_REVIEWS = 100


def validate_ids(app_ids: list[int]) -> None:
    if not 1 <= len(app_ids) <= MAX_BACKFILL_GAMES:
        raise ValueError(f"Supply 1 to {MAX_BACKFILL_GAMES} distinct Steam app IDs")
    if len(set(app_ids)) != len(app_ids) or any(
        type(value) is not int or not 0 < value < 2**31 for value in app_ids
    ):
        raise ValueError("Steam app IDs must be distinct positive 32-bit integers")


async def inspect_targets(
    db: AsyncSession, app_ids: list[int], indexed: dict[int, dict]
) -> list[dict]:
    rows = (
        await db.execute(
            select(
                Game.steam_app_id,
                Game.name,
                Game.total_reviews,
                Game.metadata_available,
                func.coalesce(
                    func.length(func.trim(Game.short_description)) > 0, False
                ).label("has_description"),
                GameEmbedding.steam_app_id.is_not(None).label("embedded"),
            )
            .outerjoin(GameEmbedding, current_embedding())
            .where(Game.steam_app_id.in_(app_ids))
        )
    ).all()
    row_by_id = {row.steam_app_id: row for row in rows}
    targets = []
    for app_id in app_ids:
        row = row_by_id.get(app_id)
        if row is None:
            status = "missing_catalogue"
        elif app_id in indexed:
            status = "already_indexed" if row.embedded else "orphan_point"
        elif (row.total_reviews or 0) < MIN_REVIEWS:
            status = "below_review_floor"
        elif row.embedded:
            status = "sync_existing"
        elif row.metadata_available is not True or not row.has_description:
            status = "missing_metadata"
        else:
            status = "generate_and_sync"
        targets.append(
            {
                "steam_app_id": app_id,
                "name": row.name if row else None,
                "total_reviews": row.total_reviews if row else None,
                "status": status,
            }
        )
    return targets


async def generate_new_embeddings(db: AsyncSession, app_ids: list[int]) -> int:
    # The audit and preview can run in the API environment without the model.
    from gamerec.ml.embedding_model import load_embedding_model
    from gamerec.services.game_embeddings import (
        generate_game_embeddings,
        save_game_embeddings,
    )

    vectors, hashes = await generate_game_embeddings(
        db, app_ids, load_embedding_model()
    )
    if set(vectors) != set(app_ids) or set(hashes) != set(app_ids):
        raise ValueError("Embedding inputs changed during backfill. Preview again.")
    if any(
        not all(isfinite(value) for value in v) or not any(v) for v in vectors.values()
    ):
        raise ValueError("Generated embedding contains invalid values")
    return await save_game_embeddings(
        db,
        vectors,
        hashes,
        settings.embeddings_model_name,
        settings.embeddings_model_revision,
        overwrite_existing=False,
    )


async def run_backfill(
    db: AsyncSession, client: AsyncQdrantClient, app_ids: list[int], *, apply: bool
) -> dict:
    validate_ids(app_ids)
    collection = settings.qdrant_game_collection
    await validate_game_collection(client, collection_name=collection)
    indexed = await get_game_point_payloads(client, app_ids, collection_name=collection)
    async with db.begin():
        if not apply:
            await db.execute(text("SET TRANSACTION READ ONLY"))
        targets = await inspect_targets(db, app_ids, indexed)
        generate_ids = [
            target["steam_app_id"]
            for target in targets
            if target["status"] == "generate_and_sync"
        ]
        sync_ids = [
            target["steam_app_id"]
            for target in targets
            if target["status"] in {"generate_and_sync", "sync_existing"}
        ]
        inserted = (
            await generate_new_embeddings(db, generate_ids)
            if apply and generate_ids
            else 0
        )

    summary = {
        "mode": "apply" if apply else "preview",
        "model_name": settings.embeddings_model_name,
        "model_revision": settings.embeddings_model_revision,
        "collection": collection,
        "targets": targets,
        "inserted_sql_vectors": inserted,
        "upserted_qdrant_points": 0,
        "verified_qdrant_ids": sorted(indexed),
    }
    if not apply or not sync_ids:
        return summary

    # SQL embeddings are committed. A Qdrant failure leaves these rows available
    # for a rerun with the same IDs, without another model invocation.
    try:
        async with db.begin():
            await db.execute(text("SET TRANSACTION READ ONLY"))
            records = await get_embedding_sync_batch(
                db, batch_size=len(sync_ids), steam_app_ids=sync_ids
            )
        if {record.steam_app_id for record in records} != set(sync_ids):
            raise RuntimeError("Expected committed embeddings are missing")
        points = build_qdrant_points(records)
        if any(
            not all(isfinite(value) for value in record.embedding)
            or not any(record.embedding)
            for record in records
        ):
            raise ValueError("Persisted embedding contains invalid values")
        # Recheck point presence before writing. This job fills gaps only.
        existing = await get_game_point_payloads(
            client, sync_ids, collection_name=collection
        )
        summary["upserted_qdrant_points"] = await upsert_game_points(
            client,
            [point for point in points if point.id not in existing],
            collection_name=collection,
        )
        verified = await get_game_point_payloads(
            client, app_ids, collection_name=collection
        )
        summary["verified_qdrant_ids"] = sorted(verified)
        if any(
            verified.get(record.steam_app_id, {}).get("input_hash") != record.input_hash
            for record in records
        ):
            raise RuntimeError("Could not verify the expected Qdrant payloads")
    except Exception as exc:
        # Record already-committed outcomes without connection URLs or secrets.
        summary["sync_error_type"] = type(exc).__name__
        print(write_artifact("search_backfill_partial", summary))
        raise
    return summary


async def main(app_ids: list[int], apply: bool) -> None:
    client = get_qdrant_client()
    try:
        async with SessionLocal() as db:
            result = await run_backfill(db, client, app_ids, apply=apply)
        print(write_artifact(f"search_backfill_{result['mode']}", result))
    finally:
        try:
            await client.close()
        finally:
            await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app_ids", nargs="+", type=int)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        validate_ids(args.app_ids)
    except ValueError as exc:
        parser.error(str(exc))
    asyncio.run(main(args.app_ids, args.apply))

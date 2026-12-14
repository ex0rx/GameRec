"""Export, import and index only the catalogue and current model vectors."""

import argparse
import asyncio
import hashlib
import json
import os
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from itertools import batched
from math import hypot, isclose, isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from typing import BinaryIO

import httpx
from qdrant_client.http.exceptions import (
    ApiException,
    ResponseHandlingException,
    UnexpectedResponse,
)
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.ml.game_text import build_game_embedding_text
from gamerec.models import Game, GameEmbedding
from gamerec.services.vector_store import (
    ensure_game_collection,
    ensure_game_payload_indexes,
    scroll_game_points,
    upsert_game_points,
)
from gamerec.services.vector_sync import EmbeddingSyncRecord, build_qdrant_points

REVISION = "d2a83c649fe1"
BATCH_SIZE = 32
MAX_LINE_SIZE = 1024 * 1024
GAME_COLUMNS = (
    "steam_app_id",
    "name",
    "last_modified",
    "price_change_number",
    "short_description",
    "is_free",
    "release_date",
    "created_at",
    "updated_at",
    "header_image",
    "review_score",
    "review_score_desc",
    "total_positive",
    "total_negative",
    "total_reviews",
    "genres",
    "categories",
    "developers",
    "publishers",
    "metadata_synced_at",
    "metadata_available",
)
EMBEDDING_COLUMNS = (
    "steam_app_id",
    "model_name",
    "model_revision",
    "input_hash",
    "embedding",
    "created_at",
)
LIST_COLUMNS = {"genres", "categories", "developers", "publishers"}


def header() -> dict:
    if settings.embeddings_vector_size != 384:
        raise ValueError(
            "The hosted catalogue requires the current 384-dimension model"
        )
    return {
        "format": 1,
        "alembic_revision": REVISION,
        "model_name": settings.embeddings_model_name,
        "model_revision": settings.embeddings_model_revision,
        "dimensions": 384,
    }


def encode(data: dict) -> bytes:
    def iso(value: date | datetime) -> str:
        if isinstance(value, datetime):
            return value.astimezone(UTC).isoformat()
        if isinstance(value, date):
            return value.isoformat()
        raise TypeError("Unexpected catalogue value")

    return (
        json.dumps(data, default=iso, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def values(row, columns: tuple[str, ...]) -> dict:
    return {key: getattr(row, key) for key in columns}


def decode_row(data: dict, columns: tuple[str, ...], model) -> dict:
    if not isinstance(data, dict) or data.keys() != set(columns):
        raise ValueError("Unexpected catalogue columns")
    result = {}
    for key, value in data.items():
        column = model.__table__.columns[key]
        kind = column.type.python_type
        if value is None and column.nullable:
            pass
        elif kind in (date, datetime) and isinstance(value, str):
            try:
                value = kind.fromisoformat(value)
            except ValueError:
                raise ValueError(f"Invalid catalogue field {key}") from None
            if isinstance(value, datetime) and value.tzinfo is None:
                raise ValueError("Catalogue timestamps must include a timezone")
        elif key in LIST_COLUMNS:
            if not isinstance(value, list) or not all(
                type(item) is str for item in value
            ):
                raise ValueError(f"Invalid catalogue field {key}")
        elif type(value) is not kind:
            raise ValueError(f"Invalid catalogue field {key}")
        result[key] = value
    return result


def valid_pair(game: Game, vector: list[float], input_hash: str) -> bool:
    return (
        0 < game.steam_app_id < 2**31
        and game.metadata_available is True
        and bool(game.name.strip())
        and bool(game.short_description and game.short_description.strip())
        and len(vector) == 384
        and all(type(value) is float and isfinite(value) for value in vector)
        and all(
            labels is None
            or (
                isinstance(labels, list) and all(type(label) is str for label in labels)
            )
            for labels in (
                game.genres,
                game.categories,
                game.developers,
                game.publishers,
            )
        )
        and isclose(sum(value * value for value in vector), 1.0, abs_tol=0.0002)
        and hashlib.sha256(build_game_embedding_text(game).encode()).hexdigest()
        == input_hash
    )


def parse_record(record: dict) -> tuple[dict, dict]:
    if record.keys() != {"game", "game_embedding"}:
        raise ValueError("Unexpected catalogue record")
    game = decode_row(record["game"], GAME_COLUMNS, Game)
    embedding = decode_row(record["game_embedding"], EMBEDDING_COLUMNS, GameEmbedding)
    if (
        game["steam_app_id"] != embedding["steam_app_id"]
        or embedding["model_name"] != settings.embeddings_model_name
        or embedding["model_revision"] != settings.embeddings_model_revision
        or not valid_pair(Game(**game), embedding["embedding"], embedding["input_hash"])
    ):
        raise ValueError(f"Invalid catalogue pair for app {game['steam_app_id']}")
    return game, embedding


def read_line(file: BinaryIO) -> bytes:
    line = file.readline(MAX_LINE_SIZE + 1)
    if len(line) > MAX_LINE_SIZE or not line.endswith(b"\n"):
        raise ValueError("Catalogue bundle is truncated or has an oversized record")
    return line


def verify_bundle(source: BinaryIO, verified: BinaryIO) -> dict:
    """Check the complete input before copying bounded, trusted rows for writes."""
    first = read_line(source)
    if first != encode(header()):
        raise ValueError(
            "Catalogue bundle format, migration or model identity mismatch"
        )
    digest = hashlib.sha256(first)
    count = previous = 0
    while True:
        line = read_line(source)
        record = json.loads(line)
        if not isinstance(record, dict):
            raise TypeError("Invalid catalogue record")
        if "manifest" in record:
            expected = {"count": count, "sha256": digest.hexdigest()}
            if not count or record != {"manifest": expected} or source.read(1):
                raise ValueError("Catalogue manifest count or checksum mismatch")
            verified.seek(0)
            return expected
        game, _ = parse_record(record)
        if game["steam_app_id"] <= previous:
            raise ValueError("Catalogue app IDs must be unique and ascending")
        previous = game["steam_app_id"]
        count += 1
        digest.update(line)
        verified.write(line)


def records(file: BinaryIO) -> Iterator[tuple[dict, dict]]:
    file.seek(0)
    for line in file:
        yield parse_record(json.loads(line))


async def require_revision(db) -> None:
    result = await db.scalars(text("SELECT version_num FROM alembic_version"))
    if result.all() != [REVISION]:
        raise ValueError(f"Database must be at reviewed Alembic revision {REVISION}")


async def export_catalogue(path: Path) -> dict:
    first = encode(header())
    digest = hashlib.sha256(first)
    count = skipped = 0
    # The finished bundle is published only after export and never replaces a file.
    with NamedTemporaryFile(dir=path.parent, prefix=".catalogue-") as output:
        output.write(first)
        async with SessionLocal.begin() as db:
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            await require_revision(db)
            result = await db.stream(
                select(Game, GameEmbedding)
                .join(GameEmbedding, Game.steam_app_id == GameEmbedding.steam_app_id)
                .where(
                    Game.metadata_available.is_(True),
                    GameEmbedding.model_name == settings.embeddings_model_name,
                    GameEmbedding.model_revision == settings.embeddings_model_revision,
                )
                .order_by(Game.steam_app_id)
                .execution_options(yield_per=BATCH_SIZE)
            )
            async for game, embedding in result:
                if not valid_pair(game, embedding.embedding, embedding.input_hash):
                    skipped += 1
                    continue
                line = encode(
                    {
                        "game": values(game, GAME_COLUMNS),
                        "game_embedding": values(embedding, EMBEDDING_COLUMNS),
                    }
                )
                if len(line) > MAX_LINE_SIZE:
                    raise ValueError(
                        f"Catalogue record for app {game.steam_app_id} is too large"
                    )
                output.write(line)
                digest.update(line)
                count += 1
        if not count:
            raise ValueError("No usable catalogue vectors found")
        manifest = {"count": count, "sha256": digest.hexdigest()}
        output.write(encode({"manifest": manifest}))
        output.flush()
        os.link(output.name, path)
    return manifest | {"skipped": skipped}


async def verify_postgres_batch(db, batch: tuple) -> None:
    app_ids = [game["steam_app_id"] for game, _ in batch]
    records = await db.execute(
        select(Game, GameEmbedding)
        .join(GameEmbedding, Game.steam_app_id == GameEmbedding.steam_app_id)
        .where(
            Game.steam_app_id.in_(app_ids),
            GameEmbedding.model_name == settings.embeddings_model_name,
            GameEmbedding.model_revision == settings.embeddings_model_revision,
        )
    )
    actual = {
        game.steam_app_id: (
            values(game, GAME_COLUMNS),
            values(vector, EMBEDDING_COLUMNS),
        )
        for game, vector in records
    }
    for game, vector in batch:
        app_id = game["steam_app_id"]
        if actual.get(app_id) != (game, vector):
            raise ValueError(f"PostgreSQL data missing or conflicting for app {app_id}")


async def import_catalogue(file: BinaryIO) -> None:
    expected_ids = {game["steam_app_id"] for game, _ in records(file)}
    async with SessionLocal.begin() as db:
        await require_revision(db)
        stored_ids = await db.stream_scalars(select(Game.steam_app_id))
        async for app_id in stored_ids:
            if app_id not in expected_ids:
                raise ValueError(
                    "Catalogue import requires a fresh or partially seeded database"
                )
        other_models = await db.scalar(
            select(func.count())
            .select_from(GameEmbedding)
            .where(
                (GameEmbedding.model_name != settings.embeddings_model_name)
                | (GameEmbedding.model_revision != settings.embeddings_model_revision)
            )
        )
        if other_models:
            raise ValueError(
                "Catalogue import target contains vectors from other models"
            )
    for batch in batched(records(file), BATCH_SIZE):
        async with SessionLocal.begin() as db:
            await db.execute(
                insert(Game).on_conflict_do_nothing(index_elements=[Game.steam_app_id]),
                [game for game, _ in batch],
                execution_options={"render_nulls": True},
            )
            await db.execute(
                insert(GameEmbedding).on_conflict_do_nothing(
                    index_elements=[
                        GameEmbedding.steam_app_id,
                        GameEmbedding.model_name,
                        GameEmbedding.model_revision,
                    ]
                ),
                [embedding for _, embedding in batch],
            )
            # Roll the whole batch back on conflict. Earlier committed batches
            # remain safe to resume because only equal rows pass this check.
            await verify_postgres_batch(db, batch)
    async with SessionLocal.begin() as db:
        games = await db.scalar(select(func.count()).select_from(Game))
        vectors = await db.scalar(select(func.count()).select_from(GameEmbedding))
        if games != len(expected_ids) or vectors != games:
            raise ValueError("PostgreSQL counts do not match the catalogue manifest")


async def index_catalogue(
    file: BinaryIO,
    manifest: dict,
    *,
    batch_size: int = BATCH_SIZE,
    concurrent_batches: int = 1,
    timeout_seconds: int | None = None,
) -> str:
    collection = f"gamerec-hosted-{manifest['sha256'][:12]}"
    async with SessionLocal.begin() as db:
        await db.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )
        await require_revision(db)
        for batch in batched(records(file), batch_size):
            await verify_postgres_batch(db, batch)

    expected_ids = {game["steam_app_id"] for game, _ in records(file)}
    client = (
        get_qdrant_client()
        if timeout_seconds is None
        else get_qdrant_client(timeout=timeout_seconds)
    )
    try:
        await ensure_game_collection(client, collection_name=collection)
        offset = None
        while True:
            points, offset = await scroll_game_points(
                client, collection_name=collection, batch_size=batch_size, offset=offset
            )
            if any(point.id not in expected_ids for point in points):
                raise ValueError(
                    "Versioned Qdrant collection contains unexpected points"
                )
            if offset is None:
                break
        await ensure_game_payload_indexes(client, collection_name=collection)

        async def write_and_verify(batch: tuple) -> None:
            points = build_qdrant_points(
                [
                    EmbeddingSyncRecord(
                        game["steam_app_id"],
                        vector["embedding"],
                        vector["input_hash"],
                        game["name"],
                        game["genres"],
                        game["categories"],
                    )
                    for game, vector in batch
                ]
            )
            existing = await client.retrieve(
                collection, [point.id for point in points], with_vectors=True
            )
            found = {point.id: point for point in existing}
            pending = []
            for point in points:
                actual = found.get(point.id)
                if actual is None:
                    pending.append(point)
                elif not matches_point(actual, point):
                    raise ValueError(f"Conflicting Qdrant point for app {point.id}")
            await upsert_game_points(client, pending, collection_name=collection)
            stored = await client.retrieve(
                collection, [point.id for point in points], with_vectors=True
            )
            found = {point.id: point for point in stored}
            if any(
                point.id not in found or not matches_point(found[point.id], point)
                for point in points
            ):
                raise ValueError("Qdrant point verification failed")

        async def retry_batch(batch: tuple) -> None:
            for attempt in range(4):
                try:
                    await write_and_verify(batch)
                    return
                except UnexpectedResponse as exc:
                    if attempt == 3 or exc.status_code not in {429, 500, 502, 503, 504}:
                        raise
                except ResponseHandlingException as exc:
                    if attempt == 3 or not isinstance(exc.source, httpx.TransportError):
                        raise
                # Recheck point identity on each attempt. A timed-out upsert
                # may already have succeeded at the server.
                await asyncio.sleep(2**attempt)

        for group in batched(batched(records(file), batch_size), concurrent_batches):
            # Each batch has distinct app IDs. Bound in-flight work while
            # waiting for the network rather than sharing a database session.
            results = await asyncio.gather(
                *(retry_batch(batch) for batch in group), return_exceptions=True
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result

        count = await client.count(collection, exact=True)
        if count.count != manifest["count"]:
            raise ValueError("Qdrant count does not match the catalogue manifest")
    finally:
        await client.close()
    return collection


def matches_point(actual, expected) -> bool:
    norm = hypot(*expected.vector)
    return (
        actual.payload == expected.payload
        and isinstance(actual.vector, list)
        and len(actual.vector) == len(expected.vector)
        and all(
            isinstance(actual_value, (float, int))
            and isclose(actual_value, expected_value / norm, abs_tol=0.000001)
            for actual_value, expected_value in zip(
                actual.vector, expected.vector, strict=True
            )
        )
    )


async def execute(args: argparse.Namespace) -> dict:
    if args.command == "export":
        return await export_catalogue(args.bundle)
    with args.bundle.open("rb") as source, TemporaryFile() as verified:
        manifest = verify_bundle(source, verified)
        if args.command == "verify":
            return manifest
        if args.target_host != engine.url.host:
            raise ValueError("Target host does not match the configured database")
        if args.command == "import":
            await import_catalogue(verified)
            return manifest
        if not 1 <= args.batch_size <= 1024:
            raise ValueError("Index batch size must be between 1 and 1024")
        if args.timeout_seconds is not None and not 5 <= args.timeout_seconds <= 120:
            raise ValueError("Index timeout must be between 5 and 120 seconds")
        collection = await index_catalogue(
            verified,
            manifest,
            batch_size=args.batch_size,
            concurrent_batches=args.concurrent_batches,
            timeout_seconds=args.timeout_seconds,
        )
        return manifest | {"collection": collection}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("export", "verify", "import", "index"):
        subparser = commands.add_parser(command)
        subparser.add_argument("bundle", type=Path)
        if command in ("import", "index"):
            subparser.add_argument("--target-host", required=True)
        if command == "index":
            subparser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
            subparser.add_argument(
                "--concurrent-batches", type=int, choices=range(1, 5), default=1
            )
            subparser.add_argument("--timeout-seconds", type=int)
    try:
        result = asyncio.run(execute(parser.parse_args()))
    except (ValueError, TypeError) as exc:
        # Parser exceptions may contain snippets of the input file.
        if isinstance(exc, json.JSONDecodeError):
            sys.exit("Catalogue operation failed: invalid JSON")
        sys.exit(str(exc))
    except (
        SQLAlchemyError,
        OSError,
        ApiException,
        ResponseHandlingException,
        httpx.HTTPError,
    ) as exc:
        sys.exit(f"Catalogue operation failed ({type(exc).__name__})")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

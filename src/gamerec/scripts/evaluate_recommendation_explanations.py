"""Read-only administrative evaluation; this does not verify HTTP authentication.

Uses only the privately configured STEAMID64_TEST. Saved evidence includes selected
owned game references, never the account identifier, cookies or entire library.
"""

import argparse
import asyncio
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from gamerec.core.config import settings
from gamerec.db import SessionLocal, engine
from gamerec.integrations.ollama import (
    OLLAMA_GENERATION_OPTIONS,
    create_ollama_client,
)
from gamerec.services.hybrid_user_recommendation import RankedCandidate
from gamerec.services.personalised_recommendation import get_user_recommendations
from gamerec.services.recommendation_evaluation import latency_summary
from gamerec.services.recommendation_explanation import (
    SYSTEM_PROMPT,
    generate_recommendation_explanation,
    get_recommendation_explanation_context,
)

CASE_SIGNALS = (
    ("highest_semantic", lambda game: -game.similarity_score),
    ("highest_affinity", lambda game: -game.affinity_score),
    ("highest_popularity", lambda game: -game.popularity_score),
    ("highest_recency", lambda game: -game.recency_score),
    (
        "lowest_personal_components",
        lambda game: 0.30 * game.similarity_score + 0.25 * game.affinity_score,
    ),
)


def select_cases(games: list[RankedCandidate]) -> list[tuple[str, int]]:
    """Relative extrema among remaining games, not absolute relevance judgements."""
    remaining = {game.steam_app_id: game for game in games}
    selected = []
    for label, key in CASE_SIGNALS:
        if not remaining:
            break
        game = min(
            remaining.values(), key=lambda value: (key(value), value.steam_app_id)
        )
        selected.append((label, game.steam_app_id))
        del remaining[game.steam_app_id]
    return selected


def parse_app_ids(value: str) -> list[int]:
    parts = value.split(",")
    if not 1 <= len(parts) <= 5 or any(
        not re.fullmatch(r"[0-9]+", part.strip()) for part in parts
    ):
        raise argparse.ArgumentTypeError("Supply one to five positive public app IDs")
    ids = [int(part) for part in parts]
    if any(appid <= 0 for appid in ids) or len(ids) != len(set(ids)):
        raise argparse.ArgumentTypeError("App IDs must be positive and unique")
    return ids


async def evaluate(
    db: AsyncSession,
    client: httpx.AsyncClient,
    identity: str,
    app_ids: list[int] | None = None,
) -> dict:
    if not re.fullmatch(r"[0-9]{17}", identity):
        raise ValueError("A valid private diagnostic account is required")
    started = time.perf_counter()
    ranked = await get_user_recommendations(db, identity, limit=100)
    selection_ms = (time.perf_counter() - started) * 1000
    selections = (
        [("explicit_selection", appid) for appid in app_ids]
        if app_ids is not None
        else select_cases(ranked)
    )
    records = []
    for label, appid in selections:
        total_started = time.perf_counter()
        record = {
            "selection": label,
            "steam_app_id": appid,
            "context": None,
            "output": None,
            "context_ms": None,
            "generation_ms": None,
            "total_ms": None,
            "fallback": False,
            "error": None,
            "manual_review": None,
        }
        try:
            context_started = time.perf_counter()
            context = await get_recommendation_explanation_context(db, identity, appid)
            record["context_ms"] = (time.perf_counter() - context_started) * 1000
            if context is None:
                record["error"] = "RecommendationUnavailable"
            else:
                record["context"] = context.model_dump(mode="json")
                record["fallback"] = not (
                    context.target.description
                    or context.target.genres
                    or context.target.categories
                )
                generation_started = time.perf_counter()
                try:
                    output = await generate_recommendation_explanation(context, client)
                    record["output"] = output.model_dump(mode="json")
                finally:
                    record["generation_ms"] = (
                        time.perf_counter() - generation_started
                    ) * 1000
        except Exception as exc:  # noqa: BLE001 -- retain categories, never private text
            record["error"] = type(exc).__name__
            # Recover read-only failed transactions before the next independent case.
            await db.rollback()
        record["total_ms"] = (time.perf_counter() - total_started) * 1000
        records.append(record)
    samples = [
        record["generation_ms"]
        for record in records
        if record["error"] is None and not record["fallback"]
    ]
    return {
        "created_at": datetime.now(UTC).isoformat(),
        "mode": "administrative_read_only_not_http_authentication_verification",
        "model": settings.ollama_model,
        "generation_options": OLLAMA_GENERATION_OPTIONS,
        "system_prompt": SYSTEM_PROMPT,
        "selection_note": "Relative extrema among remaining current top-100 results; not quality labels.",
        "latency_note": "Sequential single samples; model startup is not excluded. Not a warm HTTP benchmark.",
        "attribution_note": "Actual aggregate scores plus descriptive reference similarities, not individual causal contributions.",
        "retrieved_recommendations": len(ranked),
        "selection_ms": selection_ms,
        "missing_case_count": max(
            0, (len(app_ids) if app_ids is not None else 5) - len(records)
        ),
        "error_count": sum(record["error"] is not None for record in records),
        "generation_latency_ms": latency_summary(samples),
        "cases": records,
    }


def render_markdown(report: dict) -> str:
    lines = [
        "# Personalised recommendation explanation evaluation",
        "",
        report["mode"],
        "",
        report["selection_note"],
        report["latency_note"],
        report["attribution_note"],
        "Human quality ratings remain pending.",
        "",
    ]
    for record in report["cases"]:
        output, context = record["output"], record["context"]
        lines.extend([f"## {record['selection']} — app {record['steam_app_id']}", ""])
        if output:
            lines.extend([str(output["game_name"]), "", output["explanation"], ""])
            lines.append(
                "Related games: "
                + json.dumps(output["related_games"], ensure_ascii=False)
            )
            lines.append(
                "Matching features: "
                + json.dumps(output["matching_features"], ensure_ascii=False)
            )
        if context:
            lines.extend(
                [
                    "",
                    "Selected positive references:",
                    "```json",
                    json.dumps(
                        context["positive_history"], ensure_ascii=False, indent=2
                    ),
                    "```",
                    "Actual aggregate ranking components:",
                    "```json",
                    json.dumps(context["recommendation_signals"], indent=2),
                    "```",
                ]
            )
        lines.extend(
            [
                "",
                f"Context / generation / total ms: {record['context_ms']} / {record['generation_ms']} / {record['total_ms']}",
                f"Error: {record['error']}; manual review: pending.",
                "",
            ]
        )
    return "\n".join(lines)


async def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-ids", type=parse_app_ids)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("benchmark_results/explanations")
    )
    args = parser.parse_args(argv)
    try:
        async with SessionLocal() as db, create_ollama_client() as client:
            report = await evaluate(
                db, client, settings.steamid64_test or "", args.app_ids
            )
        args.output_dir.mkdir(parents=True, exist_ok=True)
        stem = "personalised_" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        json_path, markdown_path = (
            args.output_dir / f"{stem}.{ext}" for ext in ("json", "md")
        )
        with json_path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        with markdown_path.open("x", encoding="utf-8") as stream:
            stream.write(render_markdown(report))
        print(
            json.dumps(
                {
                    "json": str(json_path),
                    "markdown": str(markdown_path),
                    "case_count": len(report["cases"]),
                    "error_count": report["error_count"],
                }
            )
        )
    except Exception as exc:  # noqa: BLE001 -- do not expose identifiers or dependency URLs
        print(json.dumps({"diagnostic_error": type(exc).__name__}))
        raise SystemExit(1) from None
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

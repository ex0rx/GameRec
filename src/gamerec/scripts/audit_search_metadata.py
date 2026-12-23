"""Measure the stored catalogue vocabulary and replay slow Phase B lexical plans."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.dialects import postgresql

from gamerec.db import SessionLocal, engine
from gamerec.scripts.evaluate_search_quality_phase_b import FPS_GAMES
from gamerec.services.experimental_search import lexical_candidates_statement

EXAMPLE_IDS = [app_id for _, app_id in FPS_GAMES] + [892970, 1245620]


async def main(phase_b: Path) -> None:
    benchmark = json.loads(phase_b.read_text(encoding="utf-8"))
    worst = sorted(
        benchmark["methods"]["hybrid"]["queries"],
        key=lambda row: max(sample["total_ms"] for sample in row["timings"]),
        reverse=True,
    )[:5]
    result: dict = {"phase_b_source": phase_b.name}
    dialect = postgresql.dialect()
    try:
        async with SessionLocal() as db, db.begin():
            await db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            result["eligible_rows"] = await db.scalar(
                text("SELECT count(*) FROM games WHERE total_reviews >= 100")
            )
            for field in ("genres", "categories"):
                # Only internal schema column names are interpolated here.
                values = (
                    (
                        await db.execute(
                            text(f"""
                        SELECT item #>> '{{}}' AS label, count(DISTINCT steam_app_id) AS games
                        FROM games
                        CROSS JOIN LATERAL jsonb_array_elements(
                            CASE WHEN jsonb_typeof({field}) = 'array'
                                 THEN {field} ELSE '[]'::jsonb END
                        ) AS labels(item)
                        WHERE total_reviews >= 100 AND jsonb_typeof(item) = 'string'
                        GROUP BY label
                        ORDER BY games DESC, label
                        """)
                        )
                    )
                    .mappings()
                    .all()
                )
                shapes = (
                    (
                        await db.execute(
                            text(f"""
                        SELECT coalesce(jsonb_typeof({field}), 'sql_null') AS shape, count(*) AS games
                        FROM games WHERE total_reviews >= 100 GROUP BY shape ORDER BY shape
                        """)
                        )
                    )
                    .mappings()
                    .all()
                )
                result[field] = {
                    "labels": [dict(row) for row in values],
                    "column_shapes": [dict(row) for row in shapes],
                    "element_shapes": [
                        dict(row)
                        for row in (
                            await db.execute(
                                text(f"""
                                SELECT jsonb_typeof(item) AS shape, count(*) AS entries
                                FROM games
                                CROSS JOIN LATERAL jsonb_array_elements(
                                    CASE WHEN jsonb_typeof({field}) = 'array'
                                         THEN {field} ELSE '[]'::jsonb END
                                ) AS labels(item)
                                WHERE total_reviews >= 100
                                GROUP BY shape ORDER BY shape
                                """)
                            )
                        ).mappings()
                    ],
                }
            examples = (
                (
                    await db.execute(
                        text("""
                    SELECT steam_app_id, name, genres, categories, short_description, total_reviews
                    FROM games WHERE steam_app_id = ANY(:ids) ORDER BY steam_app_id
                    """),
                        {"ids": EXAMPLE_IDS},
                    )
                )
                .mappings()
                .all()
            )
            result["examples"] = [dict(row) for row in examples]
            result["slow_lexical_plans"] = []
            for row in worst:
                statement = lexical_candidates_statement(row["query"]).compile(
                    dialect=dialect, compile_kwargs={"literal_binds": True}
                )
                explain = await db.scalar(
                    text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}")
                )
                result["slow_lexical_plans"].append(
                    {
                        "query": row["query"],
                        "phase_b_hybrid_max_ms": max(
                            sample["total_ms"] for sample in row["timings"]
                        ),
                        "explain": explain,
                    }
                )
    finally:
        await engine.dispose()
    now = datetime.now(UTC)
    output = (
        Path("benchmark_results/search")
        / f"phase_c_metadata_audit_{now:%Y%m%dT%H%M%S%fZ}.json"
    )
    with output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    print(f"Wrote {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase_b_result", type=Path)
    asyncio.run(main(parser.parse_args().phase_b_result))

"""Write aggregate recommendation-quality evidence without exporting user records."""

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from typing import Any

DEFAULT_OUTPUT_ROOT = Path("benchmark_results/recommendations")
STRATEGIES = {
    "popularity": "Popularity",
    "content": "Content",
    "hybrid": "Full hybrid",
    "hybrid_without_preferences": "Hybrid without preferences",
}
METRICS = {
    "recall_at_5": "Recall@5",
    "recall_at_10": "Recall@10",
    "recall_at_20": "Recall@20",
    "precision_at_10": "Precision@10",
    "ndcg_at_10": "nDCG@10",
    "ndcg_at_20": "nDCG@20",
    "hit_rate_at_10": "Hit Rate@10",
}
SIGNALS = {
    "similarity_score": "cosine similarity",
    "popularity_score": "popularity",
    "review_quality": "review quality",
    "affinity_score": "affinity",
    "recency_score": "recency",
    "hybrid_score": "hybrid score",
}

# Fields here are deliberately explicit. The evaluator handles private input rows
# and must not accidentally include them in an exported report.
_CONFIG_NUMBERS = (
    "seed",
    "min_positives",
    "holdout_fraction",
    "max_users",
    "min_playtime_minutes",
    "min_total_reviews",
    "warm_repeats",
    "profile_candidate_k",
    "seed_game_count",
    "seed_candidate_k",
    "vector_size",
)
_CONFIG_TEXT = ("as_of", "model_name", "model_revision", "collection")
_AUDIT_NUMBERS = (
    "users",
    "users_with_synced_library",
    "users_with_nonempty_library",
    "embedded_games",
    "indexed_points",
    "interactions",
    "likes",
    "dislikes",
    "eligible_users",
    "evaluated_users",
    "holdout_targets",
    "users_with_training_preferences",
)
_SUMMARY_FIELDS = ("count", "median_ms", "p95_ms", "min_ms", "max_ms")
_TIME_STAGES = ("preparation_ms", "retrieval_ms", "scoring_ms", "total_ms")
_SKIP_REASONS = (
    "insufficient_eligible_positives",
    "unusable_training_profile",
    "user_cap",
)
_STEAM_ID = re.compile(r"(?<![0-9])[0-9]{17}(?![0-9])")


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _numeric(value: Any) -> int | float | None:
    if type(value) is int or (type(value) is float and isfinite(value)):
        return value
    return None


def _numbers(value: Any, fields: tuple[str, ...]) -> dict[str, int | float | None]:
    source = _mapping(value)
    return {key: _numeric(source[key]) for key in fields if key in source}


def _text(value: Any) -> str:
    return _STEAM_ID.sub("[redacted]", value) if isinstance(value, str) else ""


def _timings(value: Any) -> dict[str, Any]:
    source = _mapping(value)
    return {
        group: {
            stage: _numbers(_mapping(source.get(group)).get(stage), _SUMMARY_FIELDS)
            for stage in _TIME_STAGES
        }
        for group in ("first", "warm")
    }


def _strategies(value: Any) -> dict[str, Any]:
    source = _mapping(value)
    output = {}
    for key in STRATEGIES:
        strategy = _mapping(source.get(key))
        output[key] = {
            "metrics": _numbers(strategy.get("metrics"), tuple(METRICS)),
            "retrieval_coverage": _numeric(strategy.get("retrieval_coverage")),
            "timings": _timings(strategy.get("timings")),
        }
    return output


def _cases(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    output = []
    for index, case in enumerate(value[:5], start=1):
        recommendations = _mapping(_mapping(case).get("recommendations"))
        lists = {}
        for strategy in ("popularity", "content", "hybrid"):
            rows = recommendations.get(strategy)
            entries = []
            if isinstance(rows, list):
                for row in rows[:5]:
                    game = _mapping(row)
                    app_id = game.get("steam_app_id")
                    if type(app_id) is not int or not 0 < app_id < 2**31:
                        continue
                    entries.append(
                        {
                            "steam_app_id": app_id,
                            "name": _text(game.get("name")) or f"Steam app {app_id}",
                            **_numbers(game, tuple(SIGNALS)),
                        }
                    )
            lists[strategy] = entries
        output.append({"case": f"Case {index}", "recommendations": lists})
    return output


def _public_result(result: Mapping[str, Any]) -> dict[str, Any]:
    config = _mapping(result.get("configuration"))
    environment = _mapping(config.get("environment"))
    audit = _mapping(result.get("audit"))
    return {
        "configuration": {
            **_numbers(config, _CONFIG_NUMBERS),
            **{key: _text(config[key]) for key in _CONFIG_TEXT if key in config},
            "cutoffs": [5, 10, 20],
            "environment": {
                key: _text(environment[key])
                for key in ("python", "system", "architecture")
                if key in environment
            },
        },
        "audit": {
            **_numbers(audit, _AUDIT_NUMBERS),
            "library_sizes": _numbers(
                audit.get("library_sizes"),
                ("count", "min", "p25", "median", "p75", "max"),
            ),
        },
        "strategies": _strategies(result.get("strategies")),
        "cases": _cases(result.get("cases")),
        "skipped": _numbers(result.get("skipped"), _SKIP_REASONS),
        "shared_setup_ms": _numeric(result.get("shared_setup_ms")),
    }


def _cell(value: Any, precision: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{precision}f}"
    return (
        " ".join(str(value).split())
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _label(key: str) -> str:
    return key.replace("_", " ").capitalize()


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(row) + " |"
        for row in (headers, ["---"] * len(headers), *rows)
    ]


def _score_table(strategies: Mapping[str, Any]) -> list[str]:
    return _table(
        ["Strategy", *METRICS.values(), "Target retrieval coverage"],
        [
            [
                label,
                *(_cell(strategies[key]["metrics"].get(metric)) for metric in METRICS),
                _cell(strategies[key]["retrieval_coverage"]),
            ]
            for key, label in STRATEGIES.items()
        ],
    )


def _timing_table(strategies: Mapping[str, Any]) -> list[str]:
    rows = []
    for key, label in STRATEGIES.items():
        first = strategies[key]["timings"]["first"]
        warm = strategies[key]["timings"]["warm"]
        for stage in _TIME_STAGES:
            summary = warm[stage]
            rows.append(
                [
                    label,
                    _label(stage.removesuffix("_ms")),
                    _cell(first[stage].get("count")),
                    _cell(first[stage].get("median_ms"), 2),
                    _cell(summary.get("count")),
                    _cell(summary.get("median_ms"), 2),
                    _cell(summary.get("p95_ms"), 2),
                ]
            )
    return _table(
        [
            "Strategy",
            "Stage",
            "First samples",
            "First median (ms)",
            "Warm samples",
            "Warm median (ms)",
            "Warm p95 (ms)",
        ],
        rows,
    )


def _interpret(strategies: Mapping[str, Any], audit: Mapping[str, Any]) -> list[str]:
    scores = {
        key: data["metrics"].get("ndcg_at_10") for key, data in strategies.items()
    }
    comparable = {key: score for key, score in scores.items() if score is not None}
    statements = []
    if not comparable:
        statements.append("No paired ranking metrics were available.")
    else:
        highest = max(comparable.values())
        leaders = ", ".join(
            STRATEGIES[key] for key, score in comparable.items() if score == highest
        )
        statements.append(
            f"Highest observed nDCG@10: **{leaders}** ({_cell(highest)})."
        )
    full, ablated = scores["hybrid"], scores["hybrid_without_preferences"]
    if full is not None and ablated is not None:
        statements.append(
            f"Full hybrid minus the ablation was **{full - ablated:+.3f} nDCG@10**."
        )
    if (audit.get("evaluated_users") or 0) < 2:
        statements.append(
            "This sample cannot establish population-level recommendation quality or a "
            "general effect from preference feedback."
        )
    if audit.get("dislikes") == 0:
        statements.append("There were no explicit dislikes to evaluate.")
    return statements


def render_quality_report(result: Mapping[str, Any]) -> str:
    """Render the same allowlisted fields written to the JSON artifact."""
    return _render(_public_result(result))


def _render(result: Mapping[str, Any]) -> str:
    audit = result["audit"]
    strategies = result["strategies"]
    lines = [
        "# GameRec recommendation quality evaluation",
        "",
        "## Objective and dataset",
        "",
        "Compare four strategies on paired held-out playtime targets from the current catalogue.",
        "",
        *_table(
            ["Dataset characteristic", "Value"],
            [
                [_label(key), _cell(value)]
                for key, value in audit.items()
                if key != "library_sizes"
            ]
            + [
                [f"Library size ({_label(key).lower()})", _cell(value)]
                for key, value in audit["library_sizes"].items()
            ],
        ),
        "",
        "## Protocol",
        "",
        (
            "The seeded random split draws targets from owned games meeting the playtime and "
            "review floors with a usable current embedding and an indexed point. Stored "
            "interactions have cumulative playtime and lack reliable event timestamps. "
            "Catalogue facts, vectors, and reviews describe the current snapshot."
        ),
        "",
        (
            "Profile, seed, and affinity evidence contain training interactions only. Every "
            "strategy excludes training-owned games and can recommend held-out games. "
            "Both hybrid variants use the same scoring and retrieval logic. The ablation "
            "clears training preferences to unrated while retaining ownership and playtime."
        ),
        "",
        (
            "Popularity ranks from the eligible indexed catalogue by review-volume popularity. "
            "Content uses profile-only Qdrant candidates scored by similarity to positive "
            "training history. Hybrid uses both profile and seed retrieval, then the production "
            "hybrid scoring and ordering. Standalone baselines break ties by app ID. "
            "Retrieved pools can differ, so the comparison includes retrieval effects. "
            "Popularity coverage refers to the complete eligible catalogue before ranking."
        ),
        "",
        *_table(
            ["Run setting", "Value"],
            [
                [_label(key), _cell(value)]
                for key, value in result["configuration"].items()
            ],
        ),
        "",
        "## Ranking quality and preference ablation",
        "",
        (
            "Playtime is an implicit relevance proxy. The paired macro averages treat only "
            "held-out positives as relevant. Rankings are deduplicated before applying each "
            "cut-off. Recall divides by the number of held-out positives. Precision@10 "
            "divides by ten. nDCG discounts by log₂(rank + 1) and normalises against an ideal "
            "ranking of all held-out positives. Hit Rate@10 checks for at least one hit. "
            "Retrieval coverage is the fraction of held-out targets in eligible candidates "
            "before final ranking. A dash indicates unavailable data."
        ),
        "",
        *_score_table(strategies),
        "",
        *_interpret(strategies, audit),
        "",
        "## Performance",
        "",
        f"Shared setup: {_cell(result['shared_setup_ms'], 2)} ms.",
        (
            "The first observed execution per account and strategy is shown separately. It may benefit from shared setup "
            "and existing service caches. Warm figures describe repeated service execution "
            "and exclude HTTP and browser overhead. Stages without timing data show a dash."
        ),
        "",
        *_timing_table(strategies),
        "",
        "## Qualitative examples",
    ]
    cases = result["cases"]
    if not cases:
        lines.extend(["", "No real evaluation cases were available."])
    for case in cases:
        lines.extend(["", f"### {case['case']}", ""])
        for strategy, entries in case["recommendations"].items():
            lines.extend([f"**{STRATEGIES[strategy]}**", ""])
            if not entries:
                lines.extend(["No recommendations returned.", ""])
                continue
            for row in entries:
                signals = ", ".join(
                    f"{label} {_cell(row[key])}"
                    for key, label in SIGNALS.items()
                    if row.get(key) is not None
                )
                lines.append(
                    f"- {_cell(row['name'])}" + (f" ({signals})" if signals else "")
                )
            lines.append("")
    lines.extend(
        [
            "",
            "## Limitations and follow-up",
            "",
            (
                "Playtime can reflect opportunity, availability, or habit as well as enjoyment. "
                "An unlabelled game can still be a good recommendation. Approximate retrieval "
                "and index changes can affect candidate coverage between runs. Conclusions "
                "are limited to the observed sample and catalogue snapshot."
            ),
            "",
            "Skipped accounts: "
            + (
                ", ".join(
                    f"{_label(key)} ({_cell(count)})"
                    for key, count in result["skipped"].items()
                )
                or "none recorded"
            )
            + ".",
            "",
            (
                "Repeat on more consenting users with sufficient history and explicit feedback "
                "before drawing conclusions about relative quality or tuning weights."
            ),
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def write_quality_report(
    result: Mapping[str, Any],
    output_root: Path = DEFAULT_OUTPUT_ROOT,
    *,
    now: datetime | None = None,
) -> tuple[Path, Path]:
    """Create a UTC-stamped directory and return the Markdown and JSON paths."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    data = _public_result(result)
    markdown = _render(data)
    payload = json.dumps(data, allow_nan=False, ensure_ascii=False, indent=2) + "\n"
    directory = output_root / f"quality_{stamp}"
    directory.mkdir(parents=True)
    report, results = directory / "report.md", directory / "results.json"
    report.write_text(markdown, encoding="utf-8")
    results.write_text(payload, encoding="utf-8")
    return report, results

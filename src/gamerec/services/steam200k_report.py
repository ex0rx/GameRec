"""Render and save Steam-200k audit and evaluation artifacts."""

import json
from datetime import UTC, datetime
from pathlib import Path

from gamerec.services.recommendation_quality import METRIC_KEYS


def table(headers: tuple[str, ...], rows) -> list[str]:
    def line(cells) -> str:
        return (
            "| "
            + " | ".join(
                "—"
                if cell is None
                else f"{cell:.3f}"
                if isinstance(cell, float)
                else str(cell).replace("|", "&#124;").replace("\n", " ")
                for cell in cells
            )
            + " |"
        )

    return [
        line(headers),
        line(["---"] * len(headers)),
        *(line(row) for row in rows),
        "",
    ]


def render_report(result: dict) -> str:
    dataset, audit, run = (
        result[key] for key in ("dataset", "mapping_audit", "evaluation")
    )
    cfg = result["configuration"]
    lines = [
        "# GameRec Steam-200k evaluation",
        "",
        (
            "Kaggle identifies the ODbL for the database and DbCL 1.0 for its contents. "
            "[Kaggle Steam Video Games](https://www.kaggle.com/datasets/tamber/steam-video-games), "
            "[ODbL](https://opendatacommons.org/licenses/odbl/1-0/), "
            "[DbCL 1.0](https://opendatacommons.org/licenses/dbcl/1-0/)."
        ),
        "",
        "## Dataset and title coverage",
        "",
        (
            "The five headerless columns give the account, title, purchase or play event, value, "
            "and an unused field. Play values are hours, converted to nearest minutes. "
            "Purchase records establish ownership. Repeated play records retain the largest "
            "observed total. The row audit counts events before deduplication."
        ),
        "",
        *table(
            ("Measure", "Count"),
            [
                *(
                    (key, value)
                    for key, value in dataset.items()
                    if isinstance(value, int)
                ),
                *dataset["row_counts"].items(),
            ],
        ),
        *table(
            ("Distribution", "Count", "Min", "P25", "Median", "P75", "Max"),
            [
                (key.replace("_", " "), *dataset[key].values())
                for key in ("playtime_minutes", "library_sizes")
            ],
        ),
        *table(
            ("Title match", "Titles", "CSV rows", "User/title pairs", "Positive pairs"),
            [
                (status, *counts.values())
                for status, counts in audit["match_counts"].items()
            ],
        ),
        *table(("Matched catalogue check", "Count"), audit["coverage"].items()),
        *table(
            ("Examples", "Dataset title", "Candidate app IDs"),
            [
                (
                    status,
                    example["title"],
                    ", ".join(map(str, example["app_ids"])) or "—",
                )
                for status, examples in audit["match_examples"].items()
                for example in examples[:3]
            ],
        ),
        (
            "Case-insensitive exact matches have priority. Conservative separator and "
            "spacing normalization is used when there is no exact match. Multiple candidates "
            "remain ambiguous. The mapping file contains every title decision."
        ),
        "",
        "## Eligibility and protocol",
        "",
        (
            f"Each target has at least {cfg['min_playtime_minutes']} minutes of historical play, "
            f"{cfg['min_reviews']} current reviews, a usable current-model PostgreSQL vector, "
            "and a usable Qdrant vector. The same targets are used across strategies."
        ),
        "",
        *table(
            (
                "Minimum positives",
                "Original titles",
                "Mapped games",
                "Common eligible games",
            ),
            [
                (threshold, *counts.values())
                for threshold, counts in audit[
                    "eligibility_by_minimum_positives"
                ].items()
            ],
        ),
        (
            f"**{audit['eligible_users']} users** met the eligibility rules and had usable training profiles."
        ),
        "",
        (
            f"Seed {cfg['seed']} selects users and draws approximately {cfg['holdout_fraction']:.0%} "
            "of qualifying positives, leaving at least three training positives. All held-out "
            "game evidence is removed before profile, seeds, affinity and training ownership "
            "are constructed. Production review, scoring and retrieval defaults are retained. "
            "The dataset supplies no explicit preferences, so there is no preference ablation."
        ),
        "",
        (
            f"Recency scoring uses {cfg['as_of']}. The snapshot includes "
            f"{result['catalogue_snapshot']['postgres_games']:,} PostgreSQL games and "
            f"{result['catalogue_snapshot']['qdrant_points']:,} Qdrant points. "
            f"Shared audit and setup took {result['shared_setup_ms']:.0f} ms."
        ),
        "",
    ]
    if run is None or run["evaluated_users"] == 0:
        lines.extend(["## Ranking results", "", "No ranking metrics measured.", ""])
    else:
        strategies = run["strategies"]
        labels = (
            "Recall@5",
            "Recall@10",
            "Recall@20",
            "Precision@10",
            "nDCG@10",
            "nDCG@20",
            "Hit Rate@10",
        )
        lines.extend(
            [
                "## Paired ranking results",
                "",
                (
                    f"**{run['evaluated_users']} users, {run['held_out_targets']} held-out targets.** "
                    "Each user contributes equally. Precision@10 uses a denominator of ten. "
                    "Popularity coverage refers to the full eligible indexed universe before ranking. "
                    "Content and hybrid coverage refer to their eligible retrieved pools."
                ),
                (
                    f"The targets cover {run['distinct_target_games']} distinct games. "
                    f"{run['targets_in_most_played_10']} targets are in the ten most-played eligible "
                    "games by positive-user count across the source dataset."
                ),
                "",
                *table(
                    ("Strategy", *labels, "Target coverage"),
                    [
                        (
                            name,
                            *(values["metrics"][key] for key in METRIC_KEYS),
                            values["candidate_coverage"],
                        )
                        for name, values in strategies.items()
                    ],
                ),
                *table(
                    ("Strategy", "Median (ms)", "p95 (ms)"),
                    [
                        (
                            name,
                            values["latency"]["total_ms"]["median_ms"],
                            values["latency"]["total_ms"]["p95_ms"],
                        )
                        for name, values in strategies.items()
                    ],
                ),
                (
                    "Latency measures evaluator service calls locally and excludes shared setup, "
                    "HTTP routing and browser overhead. JSON includes per-stage summaries."
                ),
                "",
                *table(
                    (
                        "Hybrid vs",
                        "nDCG@10 delta",
                        "Paired bootstrap 95% interval",
                        "Wins",
                        "Ties",
                        "Losses",
                    ),
                    [
                        (
                            name,
                            values["mean_ndcg_at_10_delta"],
                            " to ".join(f"{x:+.3f}" for x in interval)
                            if (interval := values["bootstrap_95_percent_interval"])
                            else None,
                            values["wins"],
                            values["ties"],
                            values["losses"],
                        )
                        for name, values in run["paired_hybrid_ndcg_at_10"].items()
                    ],
                ),
                "## Original library size",
                "",
                f"Quality metrics are shown for cohorts with at least {cfg['min_reported_cohort_size']} evaluated users.",
                "",
                *table(
                    (
                        "Library size",
                        "Users",
                        "Mapped share",
                        "Popularity nDCG@10",
                        "Content nDCG@10",
                        "Hybrid nDCG@10",
                    ),
                    [
                        (
                            name,
                            group["users"],
                            group["mapped_library_fraction"],
                            *(
                                group["strategies"][strategy]["metrics"]["ndcg_at_10"]
                                if group["strategies"]
                                else None
                                for strategy in strategies
                            ),
                        )
                        for name, group in run["library_size_cohorts"].items()
                    ],
                ),
                "## Example recommendations",
                "",
                "An asterisk marks a held-out hit. Case numbers are local to this run.",
                "",
                *table(
                    ("Case", "Strategy", "Top five"),
                    [
                        (
                            example["case"],
                            strategy,
                            ", ".join(
                                f"{item['name'] or 'Unnamed game'}{' *' if item['held_out_hit'] else ''}"
                                for item in games
                            ),
                        )
                        for example in run["examples"]
                        for strategy, games in example["recommendations"].items()
                    ],
                ),
            ]
        )
        winner = max(
            strategies, key=lambda name: strategies[name]["metrics"]["ndcg_at_10"]
        )
        lines.extend(
            [
                "## Interpretation",
                "",
                (
                    f"**{winner}** had the highest observed macro nDCG@10. Use the paired deltas, intervals "
                    "and win/tie/loss counts to assess consistency. Candidate coverage bounds "
                    "possible recall, and the gap from coverage to Recall@20 shows additional "
                    "loss from ranking and truncation."
                ),
                "",
            ]
        )
    lines.extend(
        [
            "## Limitations",
            "",
            (
                "- The median original library is small. Minimum history selects more active users, "
                "and popularity scores may benefit from repeated popular targets and the review floor."
            ),
            (
                "- Exact and conservative matching preferentially retains names still identifiable "
                "in today's catalogue. Unmatched owned games cannot be excluded by app ID. Compare "
                "positive-pair match counts and the eligibility funnel before generalizing."
            ),
            (
                "- The random holdout simulates missing known titles. There are no event timestamps "
                "for a temporal split, and reviews, embeddings, and release-date scoring use the current "
                "catalogue. This does not measure what the recommender could have known historically."
            ),
            (
                "- Playtime is an engagement proxy. Purchases and unplayed or unobserved games "
                "supply no confirmed enjoyment or dislike. No tuning was performed."
            ),
            "",
        ]
    )
    return "\n".join(lines)


def write_outputs(directory: Path, result: dict, mapping: dict) -> Path:
    run = directory / f"steam200k_{datetime.now(UTC):%Y%m%dT%H%M%S%fZ}"
    run.mkdir(parents=True, exist_ok=False)
    for name, document in (("results.json", result), ("title_mapping.json", mapping)):
        (run / name).write_text(
            json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    (run / "report.md").write_text(render_report(result), encoding="utf-8")
    print(f"Artifacts: {run}", flush=True)
    return run

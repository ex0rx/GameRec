"""Render paired ranking, retrieval and latency results for Phase 6B."""

from gamerec.services.steam200k_report import table

RANK_METRICS = (
    ("Recall@5", "recall_at_5"),
    ("Recall@10", "recall_at_10"),
    ("Recall@20", "recall_at_20"),
    ("Precision@10", "precision_at_10"),
    ("nDCG@10", "ndcg_at_10"),
    ("nDCG@20", "ndcg_at_20"),
    ("Hit Rate@10", "hit_rate_at_10"),
)


def render_report(document: dict) -> str:
    stage = document["stage"]
    protocol, measured = document["protocol"], document["measurements"]
    strategies = measured["strategies"]
    budget_cutoffs = protocol["candidate_cutoffs"]
    lines = [
        f"# GameRec Phase 6B — {stage.title()}",
        "",
        (
            f"Evaluated {measured['users']} users and {measured['targets']} held-out games. "
            "The cohort shuffle and Phase 6B holdouts used frozen, separate seeds. "
            "Each user has identical targets across strategies."
        ),
        "",
        (
            "Phase 6A aggregate results covered these source users. This cohort design keeps "
            "Phase 6B development users out of the Phase 6B final comparison. "
            "The study reuses Steam-200k and the current catalogue."
        ),
        "",
        "## Retrieval settings",
        "",
        *table(
            (
                "Strategy",
                "Profile limit",
                "Seed count cap",
                "Per-seed limit",
                "Popularity cap",
            ),
            [
                (
                    name,
                    config["profile_limit"],
                    config["seeds"],
                    config["seed_limit"],
                    config["popularity_limit"],
                )
                for name, config in protocol["variants"].items()
                if name in strategies
            ],
        ),
        (
            "The evaluator excludes training-owned games, deduplicates by app ID, checks "
            "stored vectors and applies the production 500-review floor. The unchanged "
            "hybrid scorer uses each candidate's profile cosine, including supplemented games."
        ),
        "",
        "## Candidate quality",
        "",
        (
            "Candidate Recall@K uses the first K eligible unique candidates ordered by profile "
            "cosine for the vector strategies and review volume for popularity. Coverage uses "
            "the complete eligible retrieved pool for each vector strategy and the full eligible "
            "catalogue for popularity. Metrics in the comparison table are user macro averages."
        ),
        "",
        *table(
            (
                "Strategy",
                *(f"Candidate Recall@{k}" for k in budget_cutoffs),
                "Target coverage",
                "Mean eligible candidates",
            ),
            [
                (
                    name,
                    *(result["candidate_recall"][str(k)] for k in budget_cutoffs),
                    result["coverage"],
                    result["mean_candidate_counts"].get("eligible_pool"),
                )
                for name, result in strategies.items()
            ],
        ),
        *table(
            (
                "Strategy",
                "Targets",
                "Profile only",
                "Seed only",
                "Both sources",
                "Popularity only",
                "Raw source miss",
                "Owned",
                "Vector",
                "Metadata or reviews",
                "Below top 20",
                "Top 20",
            ),
            [
                (
                    name,
                    *(
                        counts[field]
                        for field in (
                            "total",
                            "profile_only_eligible",
                            "seed_only_eligible",
                            "both_vector_sources_eligible",
                            "popularity_only_eligible",
                            "absent_from_raw_sources",
                            "removed_as_owned",
                            "removed_for_vector",
                            "removed_for_metadata_or_reviews",
                            "eligible_below_top20",
                            "top20",
                        )
                    ),
                )
                for name, result in strategies.items()
                if (counts := result["target_counts"])
            ],
        ),
        (
            "Profile-only and seed-only counts describe the two vector branches. The popularity-only "
            "column counts additional targets from the supplement. Funnel counts distinguish "
            "a raw retrieval miss from post-retrieval filtering and final rank. For every vector "
            "strategy, JSON preserves mean row counts, overlap, deduplication and ownership losses."
        ),
        "",
        *table(
            (
                "Strategy",
                f"Top-{protocol['popular_head_cutoff']} review head targets",
                "Head retrieved",
                "Other targets",
                "Other retrieved",
            ),
            [
                (
                    name,
                    *(
                        counts[field]
                        for field in (
                            "popular_head_total",
                            "popular_head_retrieved",
                            "other_total",
                            "other_retrieved",
                        )
                    ),
                )
                for name, result in strategies.items()
                if (counts := result["target_counts"])
            ],
        ),
    ]
    if exact := measured["exact_profile_diagnostic"]:
        lines.extend(
            [
                "### Exact profile check",
                "",
                (
                    f"An exact Qdrant profile search at the production depth was compared against "
                    f"the default search on {exact['users']} development users. The comparison is "
                    "separate from timed strategy execution and does not include exact seed queries."
                ),
                "",
                *table(("Measure", "Count"), list(exact.items())),
            ]
        )
    lines.extend(
        [
            "## Ranking quality",
            "",
            *table(
                (
                    "Strategy",
                    *(label for label, _ in RANK_METRICS),
                    "Jaccard vs popularity top 10",
                    "Inter-user Jaccard",
                ),
                [
                    (
                        name,
                        *(result["metrics"][metric] for _, metric in RANK_METRICS),
                        result["top10_jaccard_with_popularity"],
                        result["mean_inter_user_top10_jaccard"],
                    )
                    for name, result in strategies.items()
                ],
            ),
            *table(
                (
                    "Strategy",
                    "nDCG@10 delta vs original",
                    "Paired bootstrap 95% interval",
                    "Wins",
                    "Ties",
                    "Losses",
                ),
                [
                    (
                        name,
                        ndcg["delta"],
                        " to ".join(f"{x:+.4f}" for x in ndcg["ci95"]),
                        ndcg["wins"],
                        ndcg["ties"],
                        ndcg["losses"],
                    )
                    for name, intervals in measured["paired_vs_original"].items()
                    if (ndcg := intervals["ndcg_at_10"])
                ],
            ),
            "## Latency",
            "",
            (
                "These are fresh sequential service calls with strategy order rotated across users. "
                "Timing excludes shared audit/setup, diagnostic sorting and exact checks. "
                "Profile and seed retrieval include Qdrant transport. Rescoring includes "
                "PostgreSQL vector reads. Ranking includes metadata, feature calculation and sorting."
            ),
            "",
            *table(
                (
                    "Strategy",
                    "Profile Qdrant median",
                    "Seeds Qdrant median",
                    "Popularity branch median",
                    "Vector rescore median",
                    "Retrieval median",
                    "Ranking median",
                    "Total median",
                    "Total p95",
                ),
                [
                    (
                        name,
                        *(
                            result["latency"].get(stage, {}).get("median_ms")
                            for stage in (
                                "qdrant_profile_ms",
                                "qdrant_seeds_ms",
                                "popularity_lookup_ms",
                                "vector_rescore_ms",
                                "retrieval_ms",
                                "scoring_ms",
                                "total_ms",
                            )
                        ),
                        result["latency"]["total_ms"]["p95_ms"],
                    )
                    for name, result in strategies.items()
                ],
            ),
            "All latency values are milliseconds. JSON includes per-stage p95 and sample counts.",
            "",
            "## User library size",
            "",
            *table(
                (
                    "Library size",
                    "Users",
                    "Strategy",
                    "Coverage",
                    "Recall@20",
                    "nDCG@10",
                ),
                [
                    (
                        label,
                        group["users"],
                        name,
                        result["coverage"],
                        result["metrics"]["recall_at_20"],
                        result["metrics"]["ndcg_at_10"],
                    )
                    for label, group in measured["library_cohorts"].items()
                    for name, result in (group["strategies"] or {}).items()
                ]
                + [
                    (label, group["users"], None, None, None, None)
                    for label, group in measured["library_cohorts"].items()
                    if group["strategies"] is None
                ],
            ),
            "## Example rankings",
            "",
            "Examples show five recommendations per strategy. An asterisk marks a held-out hit.",
            "",
            *table(
                ("Case", "Library cohort", "Strategy", "Top five"),
                [
                    (
                        example["case"],
                        example["library_cohort"],
                        name,
                        ", ".join(
                            f"{game['name'] or 'Unnamed game'}{' *' if game['held_out_hit'] else ''}"
                            for game in games[:5]
                        ),
                    )
                    for example in measured["examples"]
                    for name, games in example["strategies"].items()
                ],
            ),
            "## Decision",
            "",
            f"Frozen development selection is **{document['decision']['selected'] or 'none'}**.",
            "",
            (
                "Steam-200k records historical playtime and provides no explicit likes or dislikes. "
                "Ranking overlap measures recommendation concentration under implicit histories. "
                "It cannot establish how explicit feedback changes real-user recommendations."
            ),
            "",
        ]
    )
    decision = document["decision"]
    if stage == "development":
        lines.extend(
            table(
                ("Variant", "Failed development checks"),
                [
                    (
                        name,
                        ", ".join(
                            check for check, passed in checks.items() if not passed
                        )
                        or "None",
                    )
                    for name, checks in decision["gates"].items()
                ],
            )
        )
    else:
        lines.extend(
            [
                "The frozen candidate passed production gates."
                if decision["enable"]
                else "Retain the original production retrieval.",
                "",
            ]
        )
        if checks := decision.get("checks"):
            lines.extend(table(("Production check", "Pass"), checks.items()))
        elif reason := decision.get("reason"):
            lines.extend([f"{reason}.", ""])
    return "\n".join(lines)

"""Deterministic implicit-feedback hold-outs and binary ranking metrics."""

from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from math import log2
from random import Random
from statistics import mean

from gamerec.services.recommendation_evaluation import unique_ids

MIN_TRAINING_POSITIVES = 3
METRIC_KEYS = (
    "recall_at_5",
    "recall_at_10",
    "recall_at_20",
    "precision_at_10",
    "ndcg_at_10",
    "ndcg_at_20",
    "hit_rate_at_10",
)


@dataclass(frozen=True)
class HoldoutSplit:
    training_owned_ids: frozenset[int]
    target_ids: frozenset[int]


def split_holdout(
    owned_ids: Iterable[int],
    eligible_positive_ids: Iterable[int],
    *,
    account_key: str,
    seed: int = 42,
    min_positives: int = 5,
    holdout_fraction: float = 0.2,
) -> HoldoutSplit | None:
    """Split known positives without writing the account key into the result."""
    if min_positives <= MIN_TRAINING_POSITIVES:
        raise ValueError(
            "Minimum positives must leave room for three training positives"
        )
    if not 0 < holdout_fraction < 1:
        raise ValueError("Hold-out fraction must be strictly between zero and one")

    owned = frozenset(owned_ids)
    positives = sorted(owned.intersection(eligible_positive_ids))
    if len(positives) < min_positives:
        return None

    holdout_count = min(
        max(1, int(len(positives) * holdout_fraction)),
        len(positives) - MIN_TRAINING_POSITIVES,
    )
    targets = frozenset(
        Random(f"{seed}:{account_key}").sample(positives, holdout_count)
    )
    return HoldoutSplit(training_owned_ids=owned - targets, target_ids=targets)


def _ndcg(hits: list[bool], target_count: int, cutoff: int) -> float:
    actual = sum(1 / log2(rank + 2) for rank, hit in enumerate(hits[:cutoff]) if hit)
    ideal = sum(1 / log2(rank + 2) for rank in range(min(target_count, cutoff)))
    return actual / ideal


def holdout_metrics(
    recommended_ids: Iterable[int], target_ids: AbstractSet[int]
) -> dict[str, float] | None:
    """Score distinct ranked items. Unreturned ranks earn zero gain."""
    if not target_ids:
        return None

    target_count = len(target_ids)
    hits = [app_id in target_ids for app_id in unique_ids(tuple(recommended_ids), 20)]
    hits_at_10 = sum(hits[:10])
    return {
        "recall_at_5": sum(hits[:5]) / target_count,
        "recall_at_10": hits_at_10 / target_count,
        "recall_at_20": sum(hits) / target_count,
        "precision_at_10": hits_at_10 / 10,
        "ndcg_at_10": _ndcg(hits, target_count, 10),
        "ndcg_at_20": _ndcg(hits, target_count, 20),
        "hit_rate_at_10": float(hits_at_10 > 0),
    }


def macro_average_metrics(
    per_user: Sequence[Mapping[str, float]],
) -> dict[str, float | None]:
    """Give each eligible evaluated account equal weight."""
    return {
        key: mean(metrics[key] for metrics in per_user) if per_user else None
        for key in METRIC_KEYS
    }

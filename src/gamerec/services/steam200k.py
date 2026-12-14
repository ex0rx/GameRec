"""Parse and match Steam-200k data without any application-user access."""

import csv
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import file_digest
from pathlib import Path
from statistics import quantiles

PUNCTUATION = str.maketrans("’‘‐‑‒–—−™®©", "''------   ")


@dataclass(frozen=True)
class Interaction:
    purchased: bool = False
    minutes: int | None = None


@dataclass(frozen=True)
class TitleMatch:
    status: str
    app_ids: tuple[int, ...] = ()

    @property
    def app_id(self) -> int | None:
        return self.app_ids[0] if len(self.app_ids) == 1 else None


@dataclass(frozen=True)
class Dataset:
    histories: dict[str, dict[str, Interaction]]
    title_rows: Counter[str]
    audit: dict
    sha256: str


def distribution(values: Iterable[int]) -> dict:
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, **dict.fromkeys(("min", "p25", "median", "p75", "max"))}
    quartiles = (
        quantiles(ordered, n=4, method="inclusive") if len(ordered) > 1 else ordered * 3
    )
    return dict(
        zip(
            ("count", "min", "p25", "median", "p75", "max"),
            (len(ordered), ordered[0], *quartiles, ordered[-1]),
            strict=True,
        )
    )


def merge_interactions(left: Interaction, right: Interaction) -> Interaction:
    playtimes = [value for value in (left.minutes, right.minutes) if value is not None]
    return Interaction(left.purchased or right.purchased, max(playtimes, default=None))


def read_dataset(path: Path) -> Dataset:
    """Expect the original headerless five-column Kaggle CSV; ignore column five."""
    histories: dict[str, dict[str, Interaction]] = defaultdict(dict)
    rows: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    seen: set[tuple[str, str, str, Decimal]] = set()
    seen_events: set[tuple[str, str, str]] = set()
    with path.open("rb") as raw:
        checksum = file_digest(raw, "sha256").hexdigest()
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.reader(source, strict=True):
            counts["rows"] += 1
            if len(row) != 5:
                counts["invalid_shape"] += 1
                continue
            user, title, event, value, _ = (cell.strip() for cell in row)
            if not all((user, title, event, value)):
                counts["missing_required_field"] += 1
                continue
            if (
                not user.isascii()
                or not user.isdecimal()
                or event not in {"purchase", "play"}
            ):
                counts["invalid_identity_or_event"] += 1
                continue
            try:
                hours = Decimal(value)
                if not hours.is_finite() or not 0 <= hours <= 100_000_000:
                    raise InvalidOperation
                minutes = (
                    int((hours * 60).to_integral_value(rounding=ROUND_HALF_UP))
                    if event == "play"
                    else None
                )
            except InvalidOperation:
                counts["invalid_value"] += 1
                continue

            counts[event] += 1
            rows[title] += 1
            key = (user, title, event)
            if key in seen_events:
                counts["repeated_event"] += 1
            seen_events.add(key)
            if (*key, hours) in seen:
                counts["exact_duplicate"] += 1
            seen.add((*key, hours))
            history = histories[user]
            history[title] = merge_interactions(
                history.get(title, Interaction()),
                Interaction(purchased=event == "purchase", minutes=minutes),
            )

    if not histories:
        raise ValueError(
            "No usable interactions in the original five-column CSV format"
        )
    all_interactions = [
        item for history in histories.values() for item in history.values()
    ]
    return Dataset(
        dict(histories),
        rows,
        {
            "users": len(histories),
            "distinct_titles": len(rows),
            "user_title_interactions": len(all_interactions),
            "purchase_only_interactions": sum(
                item.purchased and item.minutes is None for item in all_interactions
            ),
            "row_counts": {
                field: counts[field]
                for field in (
                    "rows",
                    "purchase",
                    "play",
                    "invalid_shape",
                    "missing_required_field",
                    "invalid_identity_or_event",
                    "invalid_value",
                    "repeated_event",
                    "exact_duplicate",
                )
            },
            "playtime_minutes": distribution(
                item.minutes for item in all_interactions if item.minutes is not None
            ),
            "library_sizes": distribution(map(len, histories.values())),
        },
        checksum,
    )


def normalize_title(title: str) -> str:
    title = unicodedata.normalize("NFC", title).casefold().translate(PUNCTUATION)
    # Keep meaningful symbols and words. Fold only common separators.
    return " ".join(re.sub(r"[:\-]", " ", title).split())


def match_titles(
    titles: Iterable[str], catalogue: Iterable[tuple[int, str]]
) -> dict[str, TitleMatch]:
    titles = sorted(set(titles))
    exact: dict[str, set[int]] = {title.casefold(): set() for title in titles}
    normalized: dict[str, set[int]] = {
        normalize_title(title): set() for title in titles
    }
    for app_id, name in catalogue:
        if (strict := name.strip().casefold()) in exact:
            exact[strict].add(app_id)
        if (conservative := normalize_title(name)) in normalized:
            normalized[conservative].add(app_id)

    matches = {}
    for title in titles:
        literal = exact[title.casefold()]
        candidates = literal or normalized[normalize_title(title)]
        if len(candidates) == 1:
            status = "exact" if literal else "normalized"
        else:
            status = "ambiguous" if candidates else "unmatched"
        matches[title] = TitleMatch(status, tuple(sorted(candidates)))
    return matches


def map_history(
    history: dict[str, Interaction], matches: dict[str, TitleMatch]
) -> dict[int, Interaction]:
    mapped: dict[int, Interaction] = {}
    for title, interaction in history.items():
        if (app_id := matches[title].app_id) is not None:
            mapped[app_id] = merge_interactions(
                mapped.get(app_id, Interaction()), interaction
            )
    return mapped

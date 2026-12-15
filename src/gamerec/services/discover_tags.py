"""Verified Steam tag signals for a bounded Discover catalogue pilot."""

import json
import re
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from gamerec.services.hybrid_user_recommendation import CandidateRankingMetadata
from gamerec.services.search_query import has_query_operators

_SNAPSHOT = json.loads(
    Path(__file__).with_name("discover_tags.json").read_text("utf-8")
)


def _load_games(rows: dict) -> dict[int, tuple[str, frozenset[str], frozenset[str]]]:
    return {
        int(app_id): (name, frozenset(tags), frozenset(primary_tags))
        for app_id, (name, tags, primary_tags) in rows.items()
    }


_GAMES = _load_games(_SNAPSHOT["games"])
_COMPETITIVE_SHOOTERS = _load_games(_SNAPSHOT["competitive_shooters"])
_WORLD_SEARCH_GAMES = _GAMES.copy()
for _app_id, (_name, _tags, _primary_tags) in _load_games(
    _SNAPSHOT["world_progression_games"]
).items():
    _, _previous_tags, _previous_primary = _GAMES.get(
        _app_id, (_name, frozenset(), frozenset())
    )
    _WORLD_SEARCH_GAMES[_app_id] = (
        _name,
        _tags | _previous_tags,
        _primary_tags | _previous_primary,
    )
_SUPPLEMENTS = {
    int(app_id): data for app_id, data in _SNAPSHOT["metadata_supplements"].items()
}

_TAG_PATTERNS = (
    (
        "Story Rich",
        (
            r"story (?:rich|driven|focused|heavy)|narrative (?:rich|driven|focused)|"
            r"(?:strong|good|great|compelling) (?:story|narrative)"
        ),
    ),
    (
        "Choices Matter",
        r"choices matter|choices (?:change|affect|shape)|with (?:meaningful |branching )?choices",
    ),
    (
        "Farming Sim",
        r"farm(?:ing)? (?:sim(?:ulator)?s?|games?)|(?:cozy|cosy|relaxing) farming|^farming$",
    ),
    ("Relaxing", r"cozy|cosy|relaxing"),
    ("FPS", r"fps|first person shooters?"),
)
_GENRE_PATTERNS = (
    ("RPG", r"rpgs?|role playing"),
    ("Adventure", r"adventure"),
    ("Simulation", r"simulation"),
)
_WORLD_PATTERNS = (
    ("Open World", r"open worlds?|(?:vast|huge|expansive) worlds?"),
    (
        "Character Progression",
        r"character progression|character (?:builds?|building)|build variety|(?:skill|perk) trees?",
    ),
)
_FPS_PATTERN = r"fps|first person shooters?"


def _matches(text: str, pattern: str) -> bool:
    return re.search(rf"\b(?:{pattern})\b", text) is not None


def supports_cooperative_play(metadata: CandidateRankingMetadata) -> bool:
    return any("co-op" in category.casefold() for category in metadata.categories or ())


@dataclass(frozen=True)
class DiscoverTagIntent:
    tags: tuple[str, ...]
    genres: tuple[str, ...]
    cooperative: bool
    competitive_shooter: bool = False

    @property
    def combines_world_features(self) -> bool:
        return "Open World" in self.tags or "Character Progression" in self.tags

    @property
    def context_count(self) -> int:
        return len(self.genres) + int(self.cooperative)

    def support(self, metadata: CandidateRankingMetadata) -> tuple[str, ...]:
        genres = {genre.casefold() for genre in metadata.genres or ()}
        matches = tuple(genre for genre in self.genres if genre.casefold() in genres)
        if self.cooperative and supports_cooperative_play(metadata):
            return (*matches, "Co-op")
        return matches


@dataclass(frozen=True)
class DiscoverTagMatch:
    name: str
    tags: tuple[str, ...]
    primary_count: int


def detect_tag_intent(
    query: str, *, allow_cooperative_only: bool = False
) -> DiscoverTagIntent | None:
    # Leave explicit title syntax and queries with exclusions or alternatives
    # to the existing path rather than promoting an unwanted tag.
    if has_query_operators(query):
        return None
    text = " ".join(re.sub(r"[\W_]+", " ", query.casefold()).split())
    tags = tuple(label for label, pattern in _TAG_PATTERNS if _matches(text, pattern))
    genres = tuple(
        label for label, pattern in _GENRE_PATTERNS if _matches(text, pattern)
    )
    competitive_shooter = (
        _matches(text, r"competitive|ranked multiplayer|pvp|player versus player")
        and _matches(text, rf"{_FPS_PATTERN}|shooters?")
        and not _matches(text, r"non competitive|third person|top down|twin stick")
    )
    if competitive_shooter:
        tags = (*tags, "Shooter", "Competitive", "PvP")
    else:
        world_features = tuple(
            label for label, pattern in _WORLD_PATTERNS if _matches(text, pattern)
        )
        if "Story Rich" in tags or "RPG" in genres or len(world_features) > 1:
            tags = (*tags, *world_features)
    cooperative = _matches(text, r"co op|coop|cooperative")
    if not (tags or (allow_cooperative_only and cooperative)):
        return None
    return DiscoverTagIntent(
        tags=tags,
        genres=genres,
        cooperative=cooperative,
        competitive_shooter=competitive_shooter,
    )


def tag_candidates(intent: DiscoverTagIntent) -> dict[int, DiscoverTagMatch]:
    """Select verified Steam app IDs before eligibility and ranking."""
    requested = (
        (*intent.tags, *intent.genres)
        if intent.combines_world_features
        else intent.tags
    )
    wanted = set(requested)
    games = _COMPETITIVE_SHOOTERS if intent.competitive_shooter else _GAMES
    if intent.combines_world_features:
        games = _WORLD_SEARCH_GAMES
    required = wanted & {"FPS"} if intent.competitive_shooter else set()
    return {
        app_id: DiscoverTagMatch(
            name,
            tuple(tag for tag in requested if tag in tags),
            len(wanted & primary_tags),
        )
        for app_id, (name, tags, primary_tags) in games.items()
        if not wanted.isdisjoint(tags) and required <= tags
    }


def with_catalogue_supplement(
    metadata: CandidateRankingMetadata,
) -> CandidateRankingMetadata:
    """Use a dated public Store snapshot where the catalogue has missing fields."""
    data = _SUPPLEMENTS.get(metadata.steam_app_id)
    if data is None:
        return metadata
    return replace(
        metadata,
        total_reviews=(
            metadata.total_reviews
            if metadata.total_reviews is not None
            else data["review_count_lower_bound"]
        ),
        genres=metadata.genres or data["genres"],
        categories=metadata.categories or data["categories"],
        release_date=metadata.release_date or date.fromisoformat(data["release_date"]),
    )


def supplemental_review_quality(metadata: CandidateRankingMetadata) -> float | None:
    data = _SUPPLEMENTS.get(metadata.steam_app_id)
    if data is None or metadata.total_positive is not None:
        return None
    percent = data.get("positive_review_percent")
    # Store percentages are rounded. Keep their conservative lower edge.
    return (percent - 0.5) / 100 if percent is not None else None

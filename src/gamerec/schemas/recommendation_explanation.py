"""Bounded personalised evidence and validated on-demand explanation output."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

from gamerec.schemas.explanation import SearchExplanation


class ExplanationGame(BaseModel):
    steam_app_id: int
    name: str | None
    description: str | None = None
    genres: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    release_date: date | None = None

    @field_validator("name", "description")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        return (" ".join(value.split()) or None) if value is not None else None

    @field_validator("genres", "categories")
    @classmethod
    def normalize_labels(cls, values: list[str]) -> list[str]:
        return [" ".join(value.split()) for value in values if value.strip()]


class RelevantOwnedGame(ExplanationGame):
    liked: bool
    playtime_minutes: int | None
    similarity: float = Field(allow_inf_nan=False)


class RecommendationSignals(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    similarity_score: float = Field(allow_inf_nan=False)
    popularity_score: float = Field(allow_inf_nan=False)
    review_quality: float = Field(allow_inf_nan=False)
    hybrid_score: float = Field(allow_inf_nan=False)
    affinity_score: float = Field(allow_inf_nan=False)
    recency_score: float = Field(allow_inf_nan=False)


class RecommendationExplanationContext(BaseModel):
    target: ExplanationGame
    positive_history: list[RelevantOwnedGame] = Field(
        default_factory=list, max_length=5
    )
    recommendation_signals: RecommendationSignals


class RecommendationExplanationRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    steam_app_id: int = Field(gt=0)


class RecommendationExplanationOutput(SearchExplanation):
    related_game_ids: list[int] = Field(
        max_length=5,
        description="Only Steam app IDs from supplied positive_history; no duplicates",
    )

    @field_validator("related_game_ids")
    @classmethod
    def unique_references(cls, values: list[int]) -> list[int]:
        if len(values) != len(set(values)):
            raise ValueError("related_game_ids must be unique")
        return values


class RelatedGame(BaseModel):
    steam_app_id: int
    name: str | None


class RecommendationExplanationResponse(SearchExplanation):
    steam_app_id: int
    game_name: str | None
    related_games: list[RelatedGame]

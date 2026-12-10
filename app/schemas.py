"""Request and response models for the recommendation API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Budget = Literal["low", "medium", "high"]


class RecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    location: str
    budget: Budget
    cuisine: str
    min_rating: float = Field(ge=0, le=5)
    additional_preferences: str | None = None
    limit: int = Field(default=5, ge=1, le=8)
    expand_results: bool = False

    @field_validator("location", "cuisine")
    @classmethod
    def require_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty")
        return text

    @field_validator("additional_preferences")
    @classmethod
    def clean_preferences(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if len(text) > 300:
            raise ValueError("must be at most 300 characters")
        return text


class AppliedFilters(BaseModel):
    location: str
    budget: Budget | None = None
    cuisine: str
    min_rating: float


class Recommendation(BaseModel):
    id: str
    name: str
    cuisines: list[str]
    rating: float
    votes: int
    cost_for_two: int
    budget_band: Budget
    location: str
    explanation: str
    matches_filters: bool = True


class RecommendationResponse(BaseModel):
    summary: str
    applied_filters: AppliedFilters
    candidate_count: int
    used_fallback: bool
    recommendations: list[Recommendation]


class FiltersResponse(BaseModel):
    locations: list[str]
    cuisines: list[str]
    budgets: list[Budget]
    rating_min: float
    rating_max: float


class HealthResponse(BaseModel):
    status: Literal["ok", "not_ready"]
    table_loaded: bool
    row_count: int | None
    detail: str
    budget_low_max: int
    budget_medium_max: int

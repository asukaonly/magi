"""Validated model advice and host-authored trace provenance."""

from __future__ import annotations

import time

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class _StrategyAdvice(BaseModel):
    """Validate model-owned fields before marking any samples as processed."""

    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

    best_use_cases: list[str] = Field(default_factory=list)
    avoid_patterns: list[str] = Field(default_factory=list)
    recommended_approach: str = ""
    context_preferences: dict[str, float] = Field(default_factory=dict)
    failure_patterns: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("best_use_cases", "avoid_patterns", "failure_patterns")
    @classmethod
    def _concise_items(cls, values: list[str]) -> list[str]:
        return [item for item in values if item][:3]

    @model_validator(mode="after")
    def _validate_advice(self) -> "_StrategyAdvice":
        if not any((self.best_use_cases, self.avoid_patterns, self.recommended_approach,
                    self.context_preferences, self.failure_patterns)):
            raise ValueError("The response contains no strategy")
        if any(not key.strip() or not 0 <= score <= 1 for key, score in self.context_preferences.items()):
            raise ValueError("Invalid context preference")
        return self


class ExtractedStrategy(_StrategyAdvice):
    """Only the host supplies trace coverage and publication time."""

    extracted_from_traces: int = Field(default=0, ge=0)
    extracted_at: float = Field(default=0.0, ge=0.0)


def parse_strategy_response(content: str, *, trace_count: int) -> ExtractedStrategy | None:
    """Keep invalid replies and provider-supplied provenance out of learned strategies."""
    try:
        advice = _StrategyAdvice.model_validate_json(content)
    except ValidationError:
        return None
    return ExtractedStrategy(
        **advice.model_dump(), extracted_from_traces=trace_count, extracted_at=time.time(),
    )

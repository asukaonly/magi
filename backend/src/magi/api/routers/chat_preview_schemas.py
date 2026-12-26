"""Request / response models for /api/chat/preview."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from magi.config.models import LLMSettings
from magi.i18n import CommunicationLanguage
from magi.api.routers.personality_config_schemas import PersonalityConfigModel


class PreviewTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)


class PreviewDeliverySegment(BaseModel):
    """One visible preview bubble and the delay before revealing it."""

    content: str = Field(min_length=1)
    delay_ms: int = Field(ge=0, le=10_000)


class TrialComparison(BaseModel):
    """Opaque equality keys. They convey no authority to read memory."""

    model_config = ConfigDict(extra="forbid")

    context_key: str = Field(pattern="^[a-f0-9]{64}$")
    input_key: str = Field(pattern="^[a-f0-9]{64}$")


class EditorTrial(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["initial", "familiar", "close", "current"]
    category: Literal["chat", "analysis", "task"] = "chat"
    compare_with: TrialComparison | None = None
    resample: bool = False
    persona_id: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^\S+$")
    expected_updated_at: float | None = Field(default=None, ge=0, allow_inf_nan=False, strict=True)
    presentation_locale: Literal["zh", "en"] | None = None
    history_key: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def check_source(self) -> EditorTrial:
        source = (self.persona_id, self.expected_updated_at, self.presentation_locale)
        if self.mode == "current":
            if None in source:
                raise ValueError("A saved persona revision is required for a relationship trial")
        elif any(item is not None for item in (*source, self.history_key)):
            raise ValueError("An isolated preview has no saved relationship")
        return self


class TrialReceipt(TrialComparison):
    active_register: Literal["chat", "casual", "analysis", "task", "emotional", "crisis"]
    stage: Literal["initial", "familiar", "close"]
    unchanged: bool
    history_key: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


class PreviewMessageResponse(BaseModel):
    """No segments means silence or a reaction on the incoming user message."""

    segments: list[PreviewDeliverySegment]
    reaction_emoji: str | None = None
    trial: TrialReceipt | None = None


class PreviewPersonaOverride(PersonalityConfigModel):
    """Complete unsaved persona config for onboarding preview chat."""

    name: str = Field(min_length=1)


class PreviewMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Exactly one persona source is required: a known ``seed_slug`` OR an inline
    # ``persona_override``. The handler returns 400 when neither is provided.
    seed_slug: Optional[str] = Field(default=None)
    # Seed locale folder ("zh" / "en"); selects which bundled preset file the
    # ``seed_slug`` resolves against. Ignored when ``persona_override`` is set.
    locale: Literal["zh", "en"] = "en"
    communication_language: CommunicationLanguage = "auto"
    history: list[PreviewTurn] = Field(default_factory=list, max_length=20)
    message: PreviewTurn
    llm_override: Optional[LLMSettings] = Field(
        None, description="Optional unsaved LLM configuration override (onboarding)"
    )
    persona_override: Optional[PreviewPersonaOverride] = Field(
        None, description="Optional complete inline persona config (onboarding)"
    )
    trial: EditorTrial | None = None

    @model_validator(mode="after")
    def check_trial(self) -> PreviewMessageRequest:
        if self.trial:
            if self.seed_slug is not None or self.persona_override is None or self.llm_override is not None:
                raise ValueError("Editor trials require a draft and the configured model")
            if self.trial.mode == "current" and bool(self.history) != bool(self.trial.history_key):
                raise ValueError("A relationship trial requires the exact signed prefix")
            if self.message.role != "user":
                raise ValueError("A trial must answer a user message")
        return self

"""Public, turn-local reasoning controls shared by configuration and chat."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class ReasoningEffort(str, Enum):
    """Exact choices exposed by the selected transport, including toggle-only models."""

    OFF = "off"
    ON = "on"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


class FixedReasoning(BaseModel):
    """One message's choice bound to a specific model connection."""

    model_config = ConfigDict(extra="forbid", frozen=True, protected_namespaces=())

    model_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    effort: ReasoningEffort


class ReasoningOptions(BaseModel):
    """Only choices that can be expressed exactly on the current connection."""

    model_config = ConfigDict(extra="forbid", frozen=True, protected_namespaces=())

    model_key: str = Field(pattern=r"^[a-f0-9]{64}$")
    efforts: tuple[ReasoningEffort, ...] = Field(min_length=2)

    def accepts(self, choice: FixedReasoning) -> bool:
        return self.model_key == choice.model_key and choice.effort in self.efforts

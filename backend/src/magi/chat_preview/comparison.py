"""Short-lived equality checks for re-answering a draft turn, without storing prompts."""

from __future__ import annotations

import hmac
import json
import secrets
from dataclasses import dataclass

from magi.config.models import LLMScenario, LLMSettings
from magi.context.contracts import PromptPackage
from magi.personality.communication import ConversationLanguage

_SALT = secrets.token_bytes(32)


def trial_key(*values: object) -> str:
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.digest(_SALT, raw, "sha256").hex()


def model_key(llm: LLMSettings) -> str:
    """Bind private continuations to their original provider without exposing configuration."""
    selection = llm.selections.get(LLMScenario.CORE.value)
    provider = llm.providers.get(selection.provider_id) if selection else None
    return trial_key(
        "model", selection.model_dump(mode="json") if selection else None,
        provider.model_dump(mode="json") if provider else None, llm.temperature,
    )


@dataclass(frozen=True)
class TrialInputs:
    """Comparisons are local to this process. A key never grants access."""

    context_key: str
    input_key: str

    @classmethod
    def capture(
        cls, *, package: PromptPackage, llm: LLMSettings, model: str,
        language: ConversationLanguage, mode: str, category: str,
        history: list[tuple[str, str]], message: str, context_revision: str = "",
    ) -> TrialInputs:
        context_key = trial_key(
            model, model_key(llm),
            language.preference, language.fallback, mode, category, history, message,
            package.runtime_world_state, context_revision,
        )
        return cls(context_key, trial_key(context_key, package.system_prompt, package.working_context))

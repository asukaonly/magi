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


def _key(*values: object) -> str:
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.digest(_SALT, raw, "sha256").hex()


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
        selection = llm.selections.get(LLMScenario.CORE.value)
        provider = llm.providers.get(selection.provider_id) if selection else None
        context_key = _key(
            model, selection.model_dump(mode="json") if selection else None,
            provider.model_dump(mode="json") if provider else None, llm.temperature,
            language.preference, language.fallback, mode, category, history, message,
            package.runtime_world_state, context_revision,
        )
        return cls(context_key, _key(context_key, package.system_prompt, package.working_context))

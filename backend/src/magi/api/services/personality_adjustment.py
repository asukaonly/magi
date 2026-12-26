"""Scoped LLM adjustments for an unsaved persona draft."""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

from pydantic import ValidationError

from ...config.models import LLMSettings
from ...personality.authoring import IncompletePersonaError, require_persona_minimum
from ...llm import create_llm_adapter
from ...llm.draft import resolve_adapter_for_scenario
from ..routers.personality_config_schemas import (
    PersonaGenerationIntentModel,
    PersonalityConfigModel,
)
from .personality_generation.model_stages import _run_generation_stage
from .personality_generation.normalization import _deep_merge_payload
from .personality_generation.normalization_primitives import _clean_generated_text_tree


class InvalidPersonaAdjustment(ValueError):
    """The model proposed no applicable change to the current draft."""


PERSONA_ADJUSTMENT_SYSTEM_PROMPT = """You apply one scoped adjustment to an existing persona configuration.

Return ONLY one valid JSON object containing the fields that must change. This is a merge patch, not a full replacement.
Do not return markdown, explanation, unchanged fields, or generation-only metadata.

Rules:
1. Preserve identity, reference source, work, version, established facts, and unrelated behavior unless the requested scope explicitly permits them.
2. Never add biography, trauma, expertise, relationships, private facts, dependency, exclusivity, romance, or loyalty that the user did not request.
3. A request for shorter, less theatrical, less repetitive, warmer, calmer, or more direct speech should change voice/examples/situational_shifts, not identity.
4. Runtime examples must use [User: concrete user input] followed by a newline and an actual good assistant reply. The user cue is used for runtime example selection. Do not output abstract descriptions or Good:/Bad: labels.
5. Keep task, analysis, emotional, crisis, safety, and privacy behavior useful before expressive.
6. Respect the confirmed generation intent and its explicit constraints.
7. Arrays in returned fields replace existing arrays. Return the complete corrected array whenever changing one.

# Output Contract
Return a JSON patch using only schema fields allowed by the requested scope.

# Stage Quality Checks
1. The patch directly addresses the instruction.
2. The patch does not rewrite unrelated sections.
3. The patch does not introduce unsupported facts."""


_ALLOWED_ROOTS_BY_SCOPE = {
    "voice": frozenset({"idiolect", "registers", "bootstrap"}),
    "expression": frozenset(
        {"idiolect", "registers", "situational_shifts", "bootstrap"}
    ),
    "behavior": frozenset(
        {
            "identity_core",
            "registers",
            "situational_shifts",
            "closeness_growth",
            "bootstrap",
        }
    ),
    "auto": frozenset(
        {
            "idiolect",
            "registers",
            "situational_shifts",
            "closeness_growth",
            "bootstrap",
        }
    ),
}


def _filter_adjustment_patch(payload: dict[str, Any], scope: str) -> dict[str, Any]:
    allowed = _ALLOWED_ROOTS_BY_SCOPE.get(scope, _ALLOWED_ROOTS_BY_SCOPE["auto"])
    return {key: value for key, value in payload.items() if key in allowed}


async def adjust_personality_config(
    current_config: PersonalityConfigModel,
    instruction: str,
    *,
    scope: str = "auto",
    target_language: str = "English",
    intent: Optional[PersonaGenerationIntentModel] = None,
    llm_override: Optional[LLMSettings] = None,
    adapter_resolver: Callable[..., Any] = resolve_adapter_for_scenario,
    adapter_factory: Callable[..., Any] = create_llm_adapter,
) -> PersonalityConfigModel:
    """Apply one user-requested adjustment while preserving unrelated fields."""
    prompt = f"""# Target Language
{target_language}

# Adjustment Scope
{scope}

# Confirmed Generation Intent
{json.dumps(intent.model_dump() if intent is not None else None, ensure_ascii=False, indent=2)}

# User Adjustment
{instruction}

# Current Persona Configuration
{json.dumps(current_config.model_dump(), ensure_ascii=False, indent=2)}

# Task
Return only the smallest valid JSON patch that applies the adjustment."""
    raw_patch = await _run_generation_stage(
        stage_id="adjust",
        prompt=prompt,
        system_prompt=PERSONA_ADJUSTMENT_SYSTEM_PROMPT,
        max_tokens=2400,
        temperature=0.35,
        llm_override=llm_override,
        adapter_resolver=adapter_resolver,
        adapter_factory=adapter_factory,
        retry_on_json_error=True,
    )
    filtered_patch = _filter_adjustment_patch(raw_patch, scope)
    # Only clean the patch. Generation defaults must never rewrite unrelated fields.
    merged = _deep_merge_payload(current_config.model_dump(), _clean_generated_text_tree(filtered_patch))
    try:
        updated = PersonalityConfigModel.model_validate(merged, extra="forbid")
        require_persona_minimum(updated.model_dump())
    except (ValidationError, IncompletePersonaError) as exc:
        raise InvalidPersonaAdjustment("The adjustment contains invalid fields") from exc
    if updated == current_config:
        raise InvalidPersonaAdjustment("No applicable changes were returned")
    return updated


__all__ = [
    "InvalidPersonaAdjustment",
    "PERSONA_ADJUSTMENT_SYSTEM_PROMPT",
    "adjust_personality_config",
]

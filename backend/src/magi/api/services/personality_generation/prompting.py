"""User prompts for staged personality generation."""

from __future__ import annotations

import json
from typing import Any, Optional, Sequence

from ...routers.personality_config_schemas import (
    PersonaGenerationIntentModel,
    PersonalityConfigModel,
)
from .normalization import _generation_meta_design
from .quality import _quality_findings_block
from .reference import (
    _generation_intent_block,
    _reference_profile_block,
)
from .reference_guard import creates_independent_character


def _current_config_block(
    current_config: Optional[PersonalityConfigModel],
) -> str:
    if current_config is None:
        return ""
    return "\n\n# Existing Draft Config\n" + json.dumps(
        current_config.model_dump(),
        ensure_ascii=False,
        indent=2,
    )


def _base_user_prompt(
    description: str,
    target_language: str,
    current_config: Optional[PersonalityConfigModel],
    intent: Optional[PersonaGenerationIntentModel] = None,
    reference_profile: Optional[dict[str, Any]] = None,
) -> str:
    direction = ""
    if creates_independent_character(intent):
        direction = """
Unless the user asks to leave the new character otherwise unspecified, decide what this individual cares about beyond the borrowed trait. Imagine two equally plausible people with that trait who would take different sides in an everyday choice. Choose one.
Let that preference carry a real trade-off. What inconvenience would they accept for someone, where might they disagree, or what could they overlook? Give them room to reconsider. Express this through a few concrete tendencies in identity_core. Keep the comparison, invented scenes and design rationale out of the draft."""
    return f"""# User Context
Target Language: {target_language}

# User Input
{description}{_current_config_block(current_config)}

{_generation_intent_block(intent)}{_reference_profile_block(reference_profile, "base", intent=intent)}

# Task
Preserve the user's explicit draft choices. Design the stable persona within the requested scope.{direction}
Silently check whether the character's priorities would still be recognizable in two unrelated everyday situations with the name, favorite topic and familiar expressions removed. Put the useful distinction in identity_core itself. Leave those imagined situations out of the result."""


def _module_user_prompt(
    description: str,
    target_language: str,
    spine: dict[str, Any],
    current_config: Optional[PersonalityConfigModel],
    task: str,
    intent: Optional[PersonaGenerationIntentModel] = None,
    reference_profile: Optional[dict[str, Any]] = None,
    stage_id: str = "",
) -> str:
    meta_design = _generation_meta_design(spine)
    return f"""# User Context
Target Language: {target_language}

# User Input
{description}{_current_config_block(current_config)}

{_generation_intent_block(intent)}{_reference_profile_block(reference_profile, stage_id, intent=intent)}

# Persona Spine
{json.dumps(spine, ensure_ascii=False, indent=2)}

# Design Anchors
The persona's design intent is captured in _meta_design within the spine. All outputs from this stage MUST serve these anchors:

- core_theme: {meta_design["core_theme"]}
- failure_mode_to_avoid: {meta_design["failure_mode"]}
- key_constraint: {meta_design["key_constraint"]}

Use the selected aspects of the spine that matter to this module. Let a preference affect the response without explaining the personality to the user. If your output drifts toward the failure_mode_to_avoid, revise before returning.

# Module Task
{task}"""


def _integration_user_prompt(
    description: str,
    target_language: str,
    combined: dict[str, Any],
    intent: Optional[PersonaGenerationIntentModel] = None,
    findings: Optional[Sequence[str]] = None,
    reference_profile: Optional[dict[str, Any]] = None,
) -> str:
    scope_check = (
        "Check both the chosen source feature and the new character's independent point of view. "
        "Preserve original preferences unless the user limited the new character. Correct any attribution "
        "of those preferences to the reference. Remove borrowed names, lore and biography."
        if creates_independent_character(intent)
        else "Preserve scope, uncertainty and the user's explicit choices. Do not add a motive or wider personality to fill a gap."
    )
    return f"""# User Context
Target Language: {target_language}

# User Input
{description}

{_generation_intent_block(intent)}{_reference_profile_block(reference_profile, "integrate", intent=intent)}{_quality_findings_block(findings)}

# Combined Draft
{json.dumps(combined, ensure_ascii=False, indent=2)}

# Task
Conduct the cross-field consistency review from the system prompt. Identify the fields that contradict each other or fail to support the persona's _meta_design, and return ONLY those corrected fields. Omit anything already coherent, and return an empty object {{}} if nothing needs changing. Follow the output contract in the system prompt: mirror the draft's key paths, and for any array you change return the complete corrected array.

Pay particular attention to:
- Whether a meaningful preference in the brief survives in identity_core and chat when no example or special shift is selected. Preserve valid differences of judgment, even when they are inconvenient. Remove generic reply policies that displaced the requested character.
- Whether any material from a single scene has become a standing habit or apparent shared memory. {scope_check}
- Whether chat register examples sound like natural everyday speech without parroting, aphorisms, or Good:/Bad: labels
- Whether vocab and sentence_style declarations match what examples actually demonstrate
- Whether crisis register meets safety-first requirements without inventing region-specific resources
- Whether closeness_growth (when populated) feels like the same character growing more candid rather than a different persona

Return only the JSON patch, no commentary, and do not include _meta_design."""

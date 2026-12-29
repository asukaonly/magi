"""Lightweight LLM resolver for onboarding persona-generation intent."""

from __future__ import annotations

import json
import math
from typing import Any, Callable, Optional, TypeGuard

from ...config.models import LLMScenario, LLMSettings, ThinkingDepth
from ...llm import LLMProviderBridge, create_llm_adapter
from ...llm.draft import resolve_adapter_for_scenario
from ..routers.personality_config_schemas import (
    PersonaIntentResolutionModel,
    PersonaReferenceCandidateModel,
    PersonaReferenceKind,
    PersonaResolutionStatus,
)

PERSONA_INTENT_RESOLUTION_SYSTEM_PROMPT = """You resolve a short user description into persona-creation intent.

This is classification and extraction only. Do not design the persona, write dialogue, or invent backstory.
Return ONLY one valid JSON object with this shape:
{
  "status": "original" | "resolved" | "ambiguous" | "unknown",
  "confidence": 0.0,
  "candidates": [
    {
      "source_kind": "fictional_reference" | "public_person_reference" | "private_person_reference",
      "name": "",
      "aliases": [],
      "work_title": null,
      "work_aliases": [],
      "version": null,
      "context": null,
      "confidence": 0.0
    }
  ],
  "reference_focus": "",
  "explicit_constraints": []
}

Rules:
1. Use "original" when the user only describes traits, behavior, profession, mood, or an original identity without referring to a specific existing person or character.
2. Use "resolved" only when one reference is clearly identified by the user's wording.
3. Use "ambiguous" for multiple plausible people, accounts, works or versions. Return at most four genuinely distinct candidates, even when they share a name. Check bare character names for distinct well-known works even when one is dominant. Separate independently authored characters with the same name or literary origin. Do not fill a quota with speculative matches.
4. Use "unknown" when a reference needs clarification. A short handle may also be a historical name or a trait. If both readings are plausible, ask for review via unknown or ambiguous. When the entire reference is a short, nickname-like label used as the object of comparison, do not silently rewrite the label as an adjective. If there is no independent description of behavior or traits, keep that literal label as a tentative candidate with status unknown. Do not invent an identity for it. A purely descriptive style request needs no lookup.
5. A phrase such as "my friend", "my colleague", or "someone I know" is a private-person reference. Never infer private facts.
6. For a reference, copy the user's explicit favorite trait, interaction or way of thinking into reference_focus. Use a short, exact, contiguous excerpt from user_description (at most 500 characters, original wording and language). Omit the name and lookup clues. Leave it empty for original creations, unclear preferences or a name alone. Never guess from the person's reputation. Keep other explicit positive or negative requirements, including limits on invention, in explicit_constraints; do not duplicate the editable focus there.
7. Do not fabricate a work title, version, occupation, relationship, or private detail. Null is valid.
8. Confidence describes identification, not the presence of a name in the input. Merely being called a viral creator is not evidence of an identifiable account. With only an unfamiliar handle, keep the literal handle as a tentative candidate, use unknown and low confidence.
9. This step does not verify canon or public facts and must not claim that it did.
10. Put only the canonical name in name, and one title in work_title. Do not append aliases in parentheses. For a public or fictional reference include up to four high-confidence alternative spellings of the SAME subject in aliases. Include the user's nickname and the original-language spelling when known. In work_aliases give the original-language title and translations of the SAME work. Use empty arrays when uncertain and for private acquaintances. Do not invent handles, conflate adaptations, or place descriptions in aliases.
11. Context for a public lookup is limited to concise public identity clues. Omit narration about the user, redundant nickname explanations and complete sentences about the request. Never place private user information, desired traits, conversations, instructions or user preferences there. Keep creative preferences in reference_focus and explicit_constraints only. Write context and constraints in the requested target language.
12. Preserve user-provided public platform, account handle, dates or event clues in context. Do not replace an unfamiliar or recent account with a more famous namesake.
"""


def _extract_json_object(response_text: str) -> dict[str, Any]:
    text = response_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1])
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("Persona intent resolver returned a non-object JSON value")
    return payload


def _optional_text(value: Any, *, max_length: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and len(text) <= max_length else None


def _confidence(value: Any) -> float:
    try:
        confidence = float(value)
        return max(0.0, min(1.0, confidence)) if math.isfinite(confidence) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _spellings(values: Any, primary: str | None, limit: int) -> list[str]:
    if not primary or not isinstance(values, list):
        return []
    seen = {primary.casefold()}
    result: list[str] = []
    for value in values:
        text = _optional_text(value, max_length=limit)
        if text and text.casefold() not in seen and any(char.isalnum() for char in text):
            result.append(text)
            seen.add(text.casefold())
        if len(result) == 4:
            break
    return result


def _is_reference_kind(value: str) -> TypeGuard[PersonaReferenceKind]:
    return value in {"fictional_reference", "public_person_reference", "private_person_reference"}


def normalize_persona_intent_resolution(
    payload: dict[str, Any], *, description: str = ""
) -> PersonaIntentResolutionModel:
    """Normalize an LLM intent payload and derive confirmation behavior."""
    raw_candidates = payload.get("candidates")
    candidates: list[PersonaReferenceCandidateModel] = []
    seen: set[tuple[str, ...]] = set()
    rejected = not isinstance(raw_candidates, list)
    if isinstance(raw_candidates, list):
        for raw in raw_candidates:
            if not isinstance(raw, dict):
                rejected = True
                continue
            source_kind = str(raw.get("source_kind") or "").strip()
            if not _is_reference_kind(source_kind):
                rejected = True
                continue
            name = _optional_text(raw.get("name"), max_length=160)
            if not name:
                rejected = True
                continue
            work_title = _optional_text(raw.get("work_title"), max_length=240)
            version = _optional_text(raw.get("version"), max_length=240)
            context = _optional_text(raw.get("context"), max_length=1000)
            # Do not turn an invalid identifying clue into a broader name-only match.
            if any(
                raw.get(key) not in (None, "") and value is None
                for key, value in (("context", context), ("version", version), ("work_title", work_title))
            ):
                rejected = True
                continue
            key = tuple(
                " ".join((value or "").split()).casefold()
                for value in (source_kind, name, work_title, version, context)
            )
            if key in seen:
                continue
            seen.add(key)
            public = source_kind != "private_person_reference"
            candidates.append(
                PersonaReferenceCandidateModel(
                    candidate_id=f"candidate-{len(candidates) + 1}",
                    source_kind=source_kind,
                    name=name,
                    aliases=_spellings(raw.get("aliases"), name, 160) if public else [],
                    work_title=work_title,
                    work_aliases=_spellings(raw.get("work_aliases"), work_title, 240) if public else [],
                    version=version,
                    context=context,
                    confidence=_confidence(raw.get("confidence")),
                )
            )
            if len(candidates) >= 4:
                break

    raw_status = str(payload.get("status") or "").strip().lower()
    confidence = _confidence(payload.get("confidence"))
    status: PersonaResolutionStatus
    if raw_status == "original" and not candidates and not rejected and confidence >= 0.5:
        status = "original"
    elif len(candidates) > 1:
        status = "ambiguous"
    elif (
        raw_status == "resolved"
        and not rejected
        and len(candidates) == 1
        and min(confidence, candidates[0].confidence) >= 0.5
    ):
        status = "resolved"
    else:
        status = "unknown"

    focus = _optional_text(payload.get("reference_focus"), max_length=500) or ""
    if status == "original" or focus not in description or any(
        focus in (item.name, item.work_title, *item.aliases, *item.work_aliases) for item in candidates
    ):
        focus = ""
    if focus:
        for item in candidates:
            if item.source_kind != "private_person_reference" and focus in (item.context or ""):
                item.context = None
    raw_constraints = payload.get("explicit_constraints")
    constraints: list[str] = []
    if isinstance(raw_constraints, list):
        for value in raw_constraints:
            if not isinstance(value, str):
                continue
            text = value.strip()
            if text and text != focus and text not in constraints:
                constraints.append(text[:500])
    selected_candidate_id = candidates[0].candidate_id if status == "resolved" else None
    return PersonaIntentResolutionModel(
        status=status,
        candidates=candidates,
        selected_candidate_id=selected_candidate_id,
        confidence=confidence,
        requires_confirmation=status != "original",
        reference_focus=focus,
        explicit_constraints=constraints,
    )


async def resolve_persona_generation_intent(
    description: str,
    *,
    target_language: str = "English",
    llm_override: Optional[LLMSettings] = None,
    adapter_resolver: Callable[..., Any] = resolve_adapter_for_scenario,
    adapter_factory: Callable[..., Any] = create_llm_adapter,
) -> PersonaIntentResolutionModel:
    """Resolve whether a persona description references an existing prototype."""
    adapter = adapter_resolver(
        LLMScenario.CORE,
        llm_settings=llm_override,
        adapter_factory=adapter_factory,
    )
    bridge = LLMProviderBridge(adapter)
    prompt = json.dumps(
        {
            "target_language": target_language,
            "user_description": description,
        },
        ensure_ascii=False,
        indent=2,
    )
    response = await bridge.chat(
        system_prompt=PERSONA_INTENT_RESOLUTION_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=800,
        temperature=0.1,
        json_mode=True,
        thinking_depth=ThinkingDepth.NONE,
        event_context={
            "request_kind": "personality:intent_resolution",
            "agent_id": "personality_generation",
        },
    )
    return normalize_persona_intent_resolution(_extract_json_object(response), description=description)


__all__ = [
    "PERSONA_INTENT_RESOLUTION_SYSTEM_PROMPT",
    "normalize_persona_intent_resolution",
    "resolve_persona_generation_intent",
]

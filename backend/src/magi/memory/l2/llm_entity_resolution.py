"""Entity resolution prompt execution for L2."""

from __future__ import annotations

from typing import Any

from ...llm.structured_output import JsonContract, object_schema
from .llm_json_client import L2LLMJsonClientMixin
from .model_egress import bind_recipient
from .models import (
    L2BatchEntityResolutionItem,
    L2EntityResolution,
)
from .llm_priority import l2_llm_priority_for_source
from .pipeline.prompts import (
    BATCH_ENTITY_RESOLUTION_SYSTEM_PROMPT,
    ENTITY_RESOLUTION_SYSTEM_PROMPT,
    render_batch_entity_resolution_prompt,
    render_entity_resolution_prompt,
)


_RESOLUTION_FIELDS: dict[str, dict[str, Any]] = {
    "decision": {"type": "string", "enum": ["match", "unresolved", "create_new_candidate"]},
    "matched_entity_id": {"type": ["string", "null"]},
    "matched_entity_name": {"type": ["string", "null"]},
    "confidence": {"type": "number"},
    "reason_tags": {"type": "array", "items": {"type": "string"}},
    "should_merge": {"type": "boolean"},
    "canonical_name_suggestion": {"type": ["string", "null"]},
}


def _resolution_contract(*, batch: bool) -> JsonContract:
    def envelope(item: dict[str, Any]) -> dict[str, Any]:
        if batch:
            return object_schema(resolutions={"type": "array", "items": item})
        return object_schema(resolution=item)

    keys = {"mention_key": {"type": "string"}} if batch else {}
    row = object_schema(**keys, **_RESOLUTION_FIELDS)
    # Optional display and merge hints may be absent. Never infer a match or a confidence.
    accepted = {
        **row,
        "required": [*keys, "decision"],
        "properties": {**row["properties"], "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
        "if": {"properties": {"decision": {"const": "match"}}},
        "then": {"required": ["matched_entity_id", "confidence"],
                 "properties": {"matched_entity_id": {"type": "string", "minLength": 1}}},
        "else": {"if": {"properties": {"decision": {"const": "create_new_candidate"}}},
                 "then": {"required": ["confidence"]}},
    }
    return JsonContract(requested=envelope(row), accepted=envelope(accepted))


_SINGLE_RESOLUTION_SCHEMA = _resolution_contract(batch=False)
_BATCH_RESOLUTION_SCHEMA = _resolution_contract(batch=True)


def _decision(
    item: L2BatchEntityResolutionItem, raw: dict[str, Any], min_confidence: float,
) -> L2EntityResolution:
    """A match must identify a candidate supplied for this mention."""
    confidence = float(raw.get("confidence") or 0)
    if confidence >= min_confidence:
        if raw.get("decision") == "create_new_candidate":
            return L2EntityResolution(decision="create_new_candidate", confidence=confidence)
        proposed = raw.get("matched_entity_id")
        if raw.get("decision") == "match" and any(c.entity_id == proposed for c in item.candidate_entities):
            return L2EntityResolution(
                decision="match",
                matched_entity_id=proposed,
                matched_entity_name=raw.get("matched_entity_name"),
                confidence=confidence,
                reason_tags=raw.get("reason_tags", []),
                should_merge=raw.get("should_merge", False),
                canonical_name_suggestion=raw.get("canonical_name_suggestion"),
            )
    return L2EntityResolution(confidence=confidence, reason_tags=["insufficient_evidence"])


class L2LLMEntityResolutionMixin(L2LLMJsonClientMixin):
    """Resolve only mentions and candidates disclosed to this model."""

    async def resolve_entities_batch(
        self,
        *,
        items: list[L2BatchEntityResolutionItem],
        min_confidence: float = 0.8,
        source: str | None = None,
    ) -> dict[str, L2EntityResolution]:
        with bind_recipient(self) as policy:
            permitted = [
                item for item in items if policy.allows({
                    "content": item.mention.context_text, "metadata_json": item.mention.source_metadata,
                })
            ]
            raw = await self._resolve_permitted_batch(permitted, source)
        results = {item.mention_key: L2EntityResolution(reason_tags=["insufficient_evidence"]) for item in items}
        for item in permitted:
            if item.mention_key in raw:
                results[item.mention_key] = _decision(item, raw[item.mention_key], min_confidence)
        return results

    async def _resolve_permitted_batch(
        self, items: list[L2BatchEntityResolutionItem], source: str | None,
    ) -> dict[str, dict[str, Any]]:
        if not items:
            return {}
        if len(items) == 1:
            item = items[0]
            payload = await self._generate_json(
                system_prompt=ENTITY_RESOLUTION_SYSTEM_PROMPT,
                prompt=render_entity_resolution_prompt(
                    mention=item.mention, candidate_entities=item.candidate_entities,
                ),
                request_kind="memory:l2_entity_resolution",
                priority=l2_llm_priority_for_source(source),
                required_fields={"resolution": dict},
                json_schema=_SINGLE_RESOLUTION_SCHEMA,
            )
            return {item.mention_key: payload["resolution"]}

        payload = await self._generate_json(
            system_prompt=BATCH_ENTITY_RESOLUTION_SYSTEM_PROMPT,
            prompt=render_batch_entity_resolution_prompt(items=items),
            request_kind="memory:l2_entity_resolution",
            priority=l2_llm_priority_for_source(source),
            required_fields={"resolutions": list},
            json_schema=_BATCH_RESOLUTION_SCHEMA,
        )
        return {
            str(row["mention_key"]): row for row in payload["resolutions"]
            if isinstance(row, dict) and row.get("mention_key")
        }


__all__ = ["L2LLMEntityResolutionMixin"]

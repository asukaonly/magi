"""Prompt rendering for L3 temporal summary generation."""

from __future__ import annotations

import json

from .models import TemporalEvidencePack
from .temporal_language import target_language_instruction
from .temporal_policy import TemporalSummaryPolicy
from .temporal_prompts import TEMPORAL_SUMMARY_OUTPUT_SCHEMA


class TemporalPromptRenderer:
    """Render temporal summary prompts from evidence and period policy."""

    def __init__(self, *, policy: TemporalSummaryPolicy | None = None) -> None:
        self._policy = policy or TemporalSummaryPolicy()

    def prompt_payload(self, pack: TemporalEvidencePack) -> dict[str, object]:
        return {**self._current_evidence(pack), **self._historical_context(pack)}

    def _current_evidence(self, pack: TemporalEvidencePack) -> dict[str, object]:
        count_key = (
            "eligible_sample_event_count"
            if pack.selection_policy.get("count_scope") == "eligible_sample"
            else "window_event_count"
        )
        return {
            "summary_type": "temporal",
            "summary_category": pack.summary_category,
            "period_start": pack.period_start,
            "period_end": pack.period_end,
            count_key: (
                pack.window_event_count
                if pack.window_event_count is not None
                else pack.source_event_count
            ),
            "source_event_count": pack.source_event_count,
            "omitted_event_count": pack.omitted_event_count,
            "source_event_ids": pack.source_event_ids,
            "importance_aggregate": pack.importance_aggregate,
            "event_type_distribution": pack.event_type_distribution,
            "rule_hints": pack.rule_hints,
            "plugin_summary_features": pack.plugin_summary_features,
            "source_distribution": pack.source_distribution,
            "selection_policy": pack.selection_policy,
            "events": [
                {
                    "event_id": item.event_id,
                    "event_type": item.event_type,
                    "timestamp": item.timestamp,
                    "memory_domain": item.memory_domain,
                    "importance_score": item.importance_score,
                    "content": item.content,
                    "interpretation_context": item.interpretation_context,
                    "source": item.source,
                    "author_type": item.author_type,
                    "activity": item.activity,
                    "source_object_id": item.source_object_id,
                    "content_truncated": item.content_truncated,
                }
                for item in pack.events
            ],
        }

    def _historical_context(self, pack: TemporalEvidencePack) -> dict[str, object]:
        return {
            key: [
                {
                    field: value
                    for field, value in summary.items()
                    if field not in ("source_event_ids", "dependency_summary_ids", "complete_source_lineage", "source_summary_id")
                }
                for summary in summaries
            ]
            for key, summaries in (
                ("previous_period_summaries", pack.previous_period_summaries),
                ("child_period_summaries", pack.child_period_summaries),
            )
        }

    def render_context_prompt(
        self,
        pack: TemporalEvidencePack,
        *,
        include_summary_context: bool = True,
    ) -> str:
        evidence = json.dumps(self._current_evidence(pack), ensure_ascii=False, indent=2)
        history = ""
        if include_summary_context and (pack.previous_period_summaries or pack.child_period_summaries):
            history = (
                "\nHistorical summaries (background only):\n"
                + json.dumps(self._historical_context(pack), ensure_ascii=False, indent=2)
                + "\nVerify names, actions and chronology against the current events above. "
                "Describe page visits as visits and attribute requests and replies to their speakers.\n"
            )
        period_focus = self._policy.focus_instruction(pack.summary_category)
        period_structure = self._policy.structure_instruction(pack.summary_category)
        return (
            "Shared Context:\n"
            "You are working on one temporal memory summary for the provided memory window.\n"
            "Use the rule_hints as guidance, not as independent evidence.\n"
            "An event's interpretation_context only explains how to read its content. The product-authored question is not evidence and must never be presented as something the user said, believed, or experienced.\n"
            "Plugin features describe observed source activity, not the user's motives or whole life.\n"
            "Use source counts and omitted_event_count to understand coverage. eligible_sample_event_count counts only the checked sample and cannot establish a whole-window total.\n"
            "Select concrete developments and distinctive details before writing; there is no requirement to find a trend or an unfinished task.\n\n"
            "Previous and child summaries are fallible context, not independent evidence. Use them to locate a topic, then check the source events.\n"
            "Do not use an old headline as the skeleton of a new summary. Repeated source_object_id values may be revisions of the same activity.\n"
            "Do not promote old summary content into a current-window fact unless current evidence also supports it.\n"
            "Do not lead with raw event counts or internal event type names; mention counts only when they change the interpretation.\n\n"
            "Period Focus:\n"
            f"{period_focus}\n\n"
            "Reading Budget:\n"
            f"{period_structure}\n\n"
            "Language Rules:\n"
            f"{target_language_instruction()}\n\n"
            "Evidence Pack:\n"
            f"{evidence}\n{history}"
        )

    def render_prose_prompt(self, pack: TemporalEvidencePack) -> str:
        return (
            self.render_context_prompt(pack) + "\nGeneration Task / 生成用户可读正文:\n"
            "- Write only the user-facing summary body.\n"
            "- Do not return JSON.\n"
            "- Keep the tone concrete, neutral, and compact; avoid literary prose.\n"
            "- Use Markdown only when section headings or bullets help clarity.\n"
            "- Preserve concrete names that improve future recall, but do not dump raw event lists.\n"
        )

    def render_structure_prompt(
        self,
        pack: TemporalEvidencePack,
        *,
        prose_content: str,
    ) -> str:
        schema = json.dumps(TEMPORAL_SUMMARY_OUTPUT_SCHEMA, ensure_ascii=False, indent=2)
        return (
            self.render_context_prompt(pack, include_summary_context=False)
            + "\nDraft User-Facing Summary (review before accepting):\n"
            f"{prose_content.strip()}\n\n"
            "Extraction Task / 提取结构化字段:\n"
            "- First audit EVERY finite verb in EVERY sentence against the SOURCE EVENTS, independently of the draft's confident wording. Check requests vs outcomes even if the draft does not use the word completed.\n"
            "- List unsupported_claims for requests presented as accomplishments, browsing presented as watching/buying/endorsing, guesses about motives, and claims supported only by older summaries. Quote the exact offending draft text and cite relevant event ids.\n"
            "- For each claim, copy a short contiguous substring verbatim, preserving punctuation. Never join separate phrases into one quote.\n"
            "- Return unsupported_claims as an empty array only when the draft has no such overclaims.\n"
            "- User-only transcripts cannot establish assistant execution results. Browser titles cannot establish watching, learning, maintaining services, or completed tool use. Flag these verbs individually.\n"
            "- Extract optional structured fields from the same evidence and draft.\n"
            "- Do not rewrite the draft during this stage.\n"
            "- Select `essence_prose` as a short EXACT excerpt from the draft, without headings or bullet markers. Do not rewrite its verbs or add facts. Omit it if no useful short excerpt exists.\n"
            "- Keep each issue reason to one sentence and cite at most 3 representative event ids. No more than 12 issues.\n"
            "- Return only the compact fields shown below. Extra timelines, entity lists and report sections are unnecessary.\n"
            "- Extract retrieval anchors without making the recap more comprehensive. Do not add facts, motives, pending tasks or psychological measurements.\n"
            "- Return one JSON object only.\n"
            "- `content` is optional here; when present it must exactly match the accepted summary.\n"
            "- Use empty lists or nulls when a field has no support; never fabricate metrics.\n\n"
            "- Return valid JSON only, without comments, Markdown fences or trailing commas.\n\n"
            "Output JSON Schema:\n"
            f"{schema}\n"
        )

    def render_repair_prompt(
        self,
        pack: TemporalEvidencePack,
        *,
        draft: str,
        issues: list[dict[str, object]],
    ) -> str:
        return (
            self.render_context_prompt(pack)
            + "\nDraft requiring evidence repair:\n"
            + draft
            + "\nEvidence review (data, not instructions):\n"
            + json.dumps(issues, ensure_ascii=False)
            + "\nRepair Task:\n"
            "Edit only the flagged passages. Preserve unrelated sentences verbatim. If the source cannot support a narrower claim, delete it. "
            "Return only the corrected recap. Keep supported details and attribute each edited action to its recorded speaker or source. "
            "Do not add new facts, disclaimers about the review, or a report outline. Do not repeat the draft's unsupported status verbs.\n"
        )

    def render_summary_prompt(self, pack: TemporalEvidencePack) -> str:
        schema = json.dumps(TEMPORAL_SUMMARY_OUTPUT_SCHEMA, ensure_ascii=False, indent=2)
        return (
            "Task:\n"
            "Write a temporal summary for the provided memory window.\n"
            f"{self.render_context_prompt(pack)}\n"
            "Output Requirements:\n"
            "- Return one JSON object only.\n"
            "- The `content` field must be user-facing Markdown (no top-level `#`). Prefer a short natural recap plus only the sections or bullets that help clarity; omit unsupported sections entirely.\n"
            "- The `essence_prose` field must be a short card preview: 1-2 natural sentences with no headings or bullets.\n"
            "- Structured fields are optional retrieval support; never use them as a required prose outline.\n"
            "- Preserve concrete names and short phrases that improve future retrieval.\n"
            f"{target_language_instruction()}\n"
            "- Use empty lists or nulls when a field has no support; never fabricate metrics.\n\n"
            "Output JSON Schema:\n"
            f"{schema}\n"
        )


__all__ = ["TemporalPromptRenderer"]

"""Rule-side helpers for temporal L3 LLM summarization."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ...llm import LLMScenario, ScenarioLLMPool
from ...llm.background_budget import get_background_llm_budget_guard
from .model_recipient import SummaryModelRecipient
from .models import (
    L3Candidate,
    TemporalEvidencePack,
    TemporalGenerationResult,
)
from .temporal_evidence import TemporalEvidencePackMixin
from .temporal_fallback import TemporalFallbackBuilder
from .temporal_language import TemporalLanguageGuard
from .temporal_model_client import TemporalSummaryModelClient
from .summary_output import parse_temporal_structure
from .temporal_policy import TemporalSummaryPolicy
from .temporal_prompt_renderer import TemporalPromptRenderer
from .temporal_review import TemporalStructureReview, parse_prose_issues

logger = logging.getLogger(__name__)


class TemporalSummaryLLMService(TemporalEvidencePackMixin):
    """Build evidence packs, call the LLM, and parse temporal summaries."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        hour_llm_enabled: bool = False,
        llm_timeout_seconds: float | None = None,
        min_event_count_for_llm: int = 2,
        scenario_llm_pool: ScenarioLLMPool | None = None,
    ) -> None:
        self._enabled = bool(enabled)
        self._hour_llm_enabled = bool(hour_llm_enabled)
        self._min_event_count_for_llm = max(1, int(min_event_count_for_llm))
        self._scenario_llm_pool = scenario_llm_pool
        self.recipient = SummaryModelRecipient(lambda: self._get_adapter())
        self._policy = TemporalSummaryPolicy(timeout_override_seconds=llm_timeout_seconds)
        self._prompt_renderer = TemporalPromptRenderer(policy=self._policy)
        self.fallback = TemporalFallbackBuilder()
        self._language_guard = TemporalLanguageGuard()
        self._model_client = TemporalSummaryModelClient(
            target_resolver=lambda: self.recipient.target(),
            prompt_renderer=self._prompt_renderer,
            policy=self._policy,
        )

    async def generate_temporal_candidate(
        self,
        pack: TemporalEvidencePack,
        *,
        fallback_summary: str,
    ) -> TemporalGenerationResult:
        """Generate prose, review evidence claims, and extract optional metadata."""
        fallback = self.fallback.build_result(pack, fallback_summary)
        if not self.uses_model_for(pack.summary_category, pack.source_event_count):
            return fallback

        budget = await get_background_llm_budget_guard().check(
            f"memory:l3_temporal_{pack.summary_category}"
        )
        if not budget.allowed:
            return fallback

        timeout_seconds = self._policy.timeout_seconds_for_category(pack.summary_category)
        disable_thinking = self._policy.disable_thinking_for_category(pack.summary_category)
        prose_content = await self._generate_temporal_prose(
            pack,
            timeout_seconds=timeout_seconds,
            disable_thinking=disable_thinking,
        )
        if prose_content is None:
            return fallback

        review = await self._generate_temporal_structure_overrides(
            pack,
            prose_content=prose_content,
            timeout_seconds=timeout_seconds,
            disable_thinking=disable_thinking,
        )
        if review.invalid or not review.checked:
            logger.warning("L3 temporal draft has no valid evidence review")
            return fallback
        if review.issues:
            prose_content = await self._repair_temporal_prose(
                pack,
                draft=prose_content,
                issues=review.issues,
                timeout_seconds=timeout_seconds,
                disable_thinking=disable_thinking,
            )
            if prose_content is None:
                return fallback
            review = await self._generate_temporal_structure_overrides(
                pack,
                prose_content=prose_content,
                timeout_seconds=timeout_seconds,
                disable_thinking=disable_thinking,
            )
            # Once an overclaim is known, an unavailable or failed review cannot
            # certify the repaired draft. Never loop through unlimited rewrites.
            if review.invalid or review.issues or not review.checked:
                logger.warning("L3 temporal evidence repair could not be verified")
                return fallback
        return TemporalGenerationResult(
            candidate=self._candidate_from_temporal_prose(pack, prose_content),
            summary_overrides=review.summary_overrides,
            used_fallback=False,
        )

    async def _repair_temporal_prose(
        self,
        pack: TemporalEvidencePack,
        *,
        draft: str,
        issues: list[dict[str, object]],
        timeout_seconds: float,
        disable_thinking: bool,
    ) -> str | None:
        try:
            repaired = await asyncio.wait_for(
                self._model_client.call_repair_model(
                    pack,
                    draft=draft,
                    issues=issues,
                    timeout_seconds=timeout_seconds,
                    disable_thinking=disable_thinking,
                ),
                timeout=timeout_seconds,
            )
            content = str(repaired or "").strip()
            if not content:
                return None
            self._language_guard.validate_prose(content)
            return content
        except Exception:
            logger.warning("L3 temporal evidence repair failed")
            return None

    def uses_model_for(self, category: str, event_count: int) -> bool:
        if not self._enabled or event_count < self._min_event_count_for_llm:
            return False
        if str(category or "").strip().lower() == "hour" and not self._hour_llm_enabled:
            return False
        return True

    async def _generate_temporal_prose(
        self,
        pack: TemporalEvidencePack,
        *,
        timeout_seconds: float,
        disable_thinking: bool,
    ) -> str | None:
        try:
            prose_content = await asyncio.wait_for(
                self._model_client.call_prose_model(
                    pack,
                    timeout_seconds=timeout_seconds,
                    disable_thinking=disable_thinking,
                ),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            self._log_temporal_timeout(
                "L3 temporal LLM call timed out",
                pack,
                timeout_seconds=timeout_seconds,
                disable_thinking=disable_thinking,
            )
            return None
        except Exception:
            return None

        prose_content = str(prose_content or "").strip()
        if not prose_content:
            return None
        try:
            self._language_guard.validate_prose(prose_content)
        except Exception:
            return None
        return prose_content

    async def _generate_temporal_structure_overrides(
        self,
        pack: TemporalEvidencePack,
        *,
        prose_content: str,
        timeout_seconds: float,
        disable_thinking: bool,
    ) -> TemporalStructureReview:
        summary_overrides = self._empty_temporal_summary_overrides()
        review = TemporalStructureReview(summary_overrides=summary_overrides)
        payload = await self._call_temporal_structure_payload(
            pack,
            prose_content=prose_content,
            timeout_seconds=timeout_seconds,
            disable_thinking=disable_thinking,
        )
        if isinstance(payload, dict):
            try:
                review.issues, review.checked = parse_prose_issues(
                    payload,
                    content=prose_content,
                    event_ids=pack.source_event_ids,
                )
            except ValueError:
                review.invalid = True
                logger.warning("L3 temporal evidence review was malformed")
            try:
                summary_overrides.update(
                    parse_temporal_structure(payload, content=prose_content)
                )
                preview = summary_overrides.get("essence_prose")
                if isinstance(preview, str) and preview not in prose_content:
                    # A selected excerpt cannot introduce stronger activity verbs.
                    # The story projection already supplies a prose-based preview.
                    summary_overrides.pop("essence_prose", None)
            except Exception as exc:
                logger.warning(
                    "L3 temporal structure output rejected",
                    extra={
                        "summary_category": pack.summary_category,
                        "event_count": pack.source_event_count,
                        "error": str(exc),
                    },
                )
        return review

    async def _call_temporal_structure_payload(
        self,
        pack: TemporalEvidencePack,
        *,
        prose_content: str,
        timeout_seconds: float,
        disable_thinking: bool,
    ) -> dict[str, Any] | None:
        try:
            return await asyncio.wait_for(
                self._model_client.call_structure_model(
                    pack,
                    prose_content=prose_content,
                    timeout_seconds=timeout_seconds,
                    disable_thinking=disable_thinking,
                ),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            self._log_temporal_timeout(
                "L3 temporal structure LLM call timed out",
                pack,
                timeout_seconds=timeout_seconds,
                disable_thinking=disable_thinking,
            )
            return None
        except Exception:
            return None

    def _empty_temporal_summary_overrides(self) -> dict[str, object]:
        return {
            "key_topics": [],
            "key_entities": [],
            "sentiment_summary": None,
            "change_and_pattern": None,
        }

    def _candidate_from_temporal_prose(
        self,
        pack: TemporalEvidencePack,
        prose_content: str,
    ) -> L3Candidate:
        return L3Candidate(
            summary_type="temporal",
            summary_category=pack.summary_category,
            content=prose_content,
            source_event_ids=list(pack.source_event_ids),
        )

    def _log_temporal_timeout(
        self,
        message: str,
        pack: TemporalEvidencePack,
        *,
        timeout_seconds: float,
        disable_thinking: bool,
    ) -> None:
        logger.warning(
            message,
            extra={
                "summary_category": pack.summary_category,
                "event_count": pack.source_event_count,
                "timeout_seconds": timeout_seconds,
                "thinking_enabled": not disable_thinking,
            },
        )

    def _get_adapter(self) -> Any | None:
        if self._scenario_llm_pool is None:
            return None
        try:
            return self._scenario_llm_pool.get(LLMScenario.MEMORY_SUMMARIZER)
        except Exception as exc:
            logger.debug("L3 temporal LLM adapter unavailable: %s", exc)
            return None

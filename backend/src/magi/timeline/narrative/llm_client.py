"""Scenario-bound JSON transport for the timeline diary."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
import hashlib
import json

from ...config.models import LLMScenario
from ...core.logger import get_logger
from ...llm import ScenarioLLMPool
from ...memory.l2.llm_json_client import L2LLMJsonClientMixin, L2LLMJsonError
from ...memory.l2.model_egress import bind_recipient, bound_recipient
from ...memory.l2.projection.errors import ProjectionInputsChangedError
from ...memory.model_egress import MemoryModelEgress
from .evidence import DiaryEvidence
from .output_schema import DiaryNarrativeOutput
from .prompts import DIARY_NARRATIVE_SYSTEM_PROMPT, assign_short_ids, build_diary_narrative_user_prompt

logger = get_logger("magi.timeline.narrative.llm_client")
_SCENARIO = LLMScenario.TIMELINE_DIARY_NARRATIVE


class DiaryNarrativeLLMClient(L2LLMJsonClientMixin):
    """Bind the recipient before selecting any originals, including for retries."""

    def __init__(self, *, scenario_llm_pool: ScenarioLLMPool | None) -> None:
        self._scenario_llm_pool = scenario_llm_pool

    @contextmanager
    def bind(self) -> Iterator[MemoryModelEgress | None]:
        """Skip even evidence collection if no diary adapter is available."""
        with bind_recipient(self, scenario=_SCENARIO) as policy:
            recipient = bound_recipient(self)
            yield policy if recipient and recipient.target else None

    def check_recipient(self) -> None:
        recipient = bound_recipient(self)
        if not recipient or recipient.scenario != _SCENARIO or not recipient.target:
            raise ProjectionInputsChangedError("Diary recipient is unavailable")
        recipient.snapshot.check(recipient.target[0], self._get_adapter(scenario=_SCENARIO))

    async def generate(
        self,
        *,
        scale: str,
        period_start: float,
        period_end: float,
        evidence: DiaryEvidence,
        check_sources: Callable[[], Awaitable[None]],
    ) -> DiaryNarrativeOutput:
        """Use only the bound selection. Invalid JSON or missing capacity cannot replace a diary."""
        if not evidence.event_ids:
            return DiaryNarrativeOutput()
        self.check_recipient()
        prompt, short_to_full = _build_generation_prompt(
            scale=scale, period_start=period_start, period_end=period_end, evidence=evidence,
        )
        try:
            raw = await self._generate_json(
                system_prompt=DIARY_NARRATIVE_SYSTEM_PROMPT,
                prompt=prompt,
                request_kind="timeline_diary_narrative",
                scenario=_SCENARIO,
                check_sources=check_sources,
            )
        except L2LLMJsonError as exc:
            logger.warning("Timeline diary generation unavailable", error_type=type(exc).__name__)
            return DiaryNarrativeOutput()
        output = DiaryNarrativeOutput.from_raw(raw)
        output.slices = [item for item in output.slices if item.episode_id in short_to_full]
        for item in output.slices:
            item.episode_id = short_to_full[item.episode_id]
        return output


def diary_input_fingerprint(
    *, scale: str, period_start: float, period_end: float, evidence: DiaryEvidence,
) -> str:
    prompt, episode_ids = _build_generation_prompt(
        scale=scale, period_start=period_start, period_end=period_end, evidence=evidence,
    )
    payload = json.dumps(
        [DIARY_NARRATIVE_SYSTEM_PROMPT, prompt, episode_ids, evidence.sources], ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _build_generation_prompt(
    *, scale: str, period_start: float, period_end: float, evidence: DiaryEvidence,
) -> tuple[str, dict[str, str]]:
    short_episodes, short_to_full = assign_short_ids(evidence.episodes)
    prompt = build_diary_narrative_user_prompt(
        scale=scale, period_start=period_start, period_end=period_end, episodes=short_episodes,
        excerpts_by_episode={short: evidence.excerpts[full] for short, full in short_to_full.items()},
    )
    return prompt, short_to_full

"""Context window compaction for function-calling loops.

When the accumulated messages approach the active model's context window
limit, this module summarises older conversation history via an LLM call
(or retains the same raw tail when summarization is unavailable) and
replaces the original messages with a compact boundary + summary.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List
from uuid import uuid4

from ...config.models import LLMScenario, ThinkingDepth
from ...llm.window_budget import (
    ContextWindowBudget,
    ContextWindowUsage,
    GENERAL_SUMMARY_OUTPUT_PROFILE,
    build_context_window_budget,
    estimate_message_tokens,
    measure_provider_prompt_usage,
    resolve_summary_output_tokens,
)
from ...context.summary_generation import (
    SummaryChunkRequest,
    generate_cumulative_summary,
    resolve_cumulative_summary_output_tokens,
)
from ...llm.model_context import (
    ModelContextProfile,
    ResolvedModel,
    unknown_model_context,
)
from ...llm.provider_bridge import LLMProviderBridge
from ...llm.provider_bridge.models import ProviderResponse
from ...utils.model_context_messages import (
    ModelContextItemKind,
    build_runtime_message,
    infer_model_context_item_kind,
    is_user_authored_message,
    is_runtime_owned_context_message,
)
from magi.control.run_control import RunControl
from magi.llm.cancellable_client import CancellationRaised, RetractRaised, run_interruptible
from . import compaction_prompt
from .model_attempt import ModelDecision, attach_usage
from .task_budget import (
    TaskBudgetExceeded,
    prepay_task_llm_calls,
    reserve_task_llm_calls,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Maximum consecutive compaction failures before the circuit breaker trips.
_MAX_CONSECUTIVE_FAILURES = 3
_CIRCUIT_RETRY_SECONDS = 60.0


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class CompactionResult:
    """Outcome of a compaction attempt."""

    compacted: bool
    messages: List[Dict[str, Any]]
    summary_text: str = ""
    original_message_count: int = 0
    kept_message_count: int = 0
    failure_reason: str | None = None


# ---------------------------------------------------------------------------
# Message grouping helpers
# ---------------------------------------------------------------------------


def _group_messages_by_round(messages: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Group messages into API rounds.

    Each round starts with an assistant message and includes all subsequent
    non-assistant messages (user replies, tool results) until the next
    assistant message.  If the conversation starts with user/system
    messages they form a leading group.
    """
    groups: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []

    for msg in messages:
        role = msg.get("role", "")
        if role == "assistant" and current:
            groups.append(current)
            current = []
        current.append(msg)

    if current:
        groups.append(current)

    return groups


def _group_messages_by_user_turn(
    messages: List[Dict[str, Any]],
) -> List[List[Dict[str, Any]]]:
    """Group initial conversation history into complete user-led turns."""
    groups: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []

    for message in messages:
        if is_user_authored_message(message) and current:
            groups.append(current)
            current = []
        current.append(message)

    if current:
        groups.append(current)

    return groups


def _latest_runtime_owned_context(
    messages: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Keep only the active snapshot of each runtime-owned context layer."""

    latest: dict[ModelContextItemKind, dict[str, Any]] = {}
    for message in reversed(messages):
        if is_runtime_owned_context_message(message):
            latest.setdefault(infer_model_context_item_kind(message), message)
    return list(reversed(latest.values()))


def _partition_history(
    messages: list[dict[str, Any]],
    *,
    preserve_user_turns: bool,
    active_instruction_count: int,
    tail_tokens: int,
    message_capacity: int,
    boundary: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Divide older history from intact recent groups and mandatory state in one pass."""
    runtime = _latest_runtime_owned_context(messages)
    history = [m for m in messages if not is_runtime_owned_context_message(m)]
    users = [i for i, message in enumerate(history) if is_user_authored_message(message)]
    active = users[-max(1, active_instruction_count):]
    start = active[0] if active else len(history)
    pinned = {
        i for i in range(start, len(history))
        if infer_model_context_item_kind(history[i]) in {
            ModelContextItemKind.USER_MESSAGE,
            ModelContextItemKind.RUNTIME_OBSERVATION,
            ModelContextItemKind.RUNTIME_CONTROL,
        }
    }
    fixed = [boundary, *runtime, *(m for i, m in enumerate(history) if i in pinned)]
    remaining = min(tail_tokens, message_capacity - estimate_message_tokens(fixed))
    groups = _group_messages_by_user_turn(history) if preserve_user_turns else _group_messages_by_round(history)
    keep_from = len(history)
    for group in reversed(groups):
        index = keep_from - len(group)
        optional = [msg for i, msg in enumerate(group, index) if i not in pinned]
        cost = estimate_message_tokens(optional) if optional else 0
        # The newest complete request or tool round is irreducible, even at the hard limit.
        if keep_from < len(history) and cost > remaining:
            break
        remaining -= cost
        keep_from = index

    older = []
    recent = list(runtime)
    for i, message in enumerate(history):
        if i in pinned or i >= keep_from:
            recent.append(message)
        elif infer_model_context_item_kind(message) != ModelContextItemKind.RUNTIME_CONTROL:
            older.append(message)
    return older, recent


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class ContextCompactor:
    """Monitors context size and compacts when approaching the limit."""

    def __init__(
        self,
        *,
        scenario_llm_pool: Any | None = None,
        context_window: int | None = None,
        budget_provider: Callable[[], ContextWindowBudget] | None = None,
        on_event: Any | None = None,
        before_dispatch: Callable[[], Awaitable[None]] | None = None,
        control: RunControl | None = None,
    ) -> None:
        self._scenario_llm_pool = scenario_llm_pool
        self._static_context_window = context_window
        self._budget_provider = budget_provider
        self._on_event = on_event
        self._before_dispatch = before_dispatch
        self._control = control
        self._consecutive_failures = 0
        self._circuit_opened_at: float | None = None
        # Track the last provider-reported input token count so that
        # callers can feed us an accurate number.
        self._last_input_tokens: int | None = None

    # -- configuration helpers ------------------------------------------------

    @property
    def effective_window(self) -> int:
        return self._current_budget().context_window

    @property
    def compact_threshold(self) -> int:
        return self._current_budget().compaction_trigger_tokens

    def _current_budget(self) -> ContextWindowBudget:
        if self._budget_provider is not None:
            return self._budget_provider()
        return build_context_window_budget(
            ModelContextProfile(
                provider_id="unknown",
                model_id="unknown",
                context_window=self._static_context_window,
                max_output_tokens=None,
            )
        )

    def update_context_window(self, context_window: int | None) -> None:
        if context_window is not None and context_window > 0:
            self._static_context_window = context_window

    # -- token tracking -------------------------------------------------------

    def begin_run(self) -> None:
        """Discard provider usage from an earlier execution run."""
        self._last_input_tokens = None

    def invalidate_recorded_usage(self) -> None:
        """Discard provider usage after the provider-facing prompt changes."""
        self._last_input_tokens = None

    def record_input_tokens(self, input_tokens: int) -> None:
        """Feed provider-reported input token count after each LLM call."""
        if input_tokens > 0:
            self._last_input_tokens = input_tokens

    def get_usage(self) -> dict[str, int] | None:
        """Return current context window usage snapshot, or *None* if unknown."""
        if self._last_input_tokens is None or self._last_input_tokens <= 0:
            return None
        budget = self._current_budget()
        return {
            "used_tokens": self._last_input_tokens,
            "context_window": budget.context_window,
            "window_size": budget.context_window,
            "input_capacity": budget.input_capacity,
            "compaction_threshold": budget.compaction_trigger_tokens,
            "threshold": budget.compaction_trigger_tokens,
        }

    def measure_usage(
        self,
        messages: List[Dict[str, Any]],
        *,
        prompt_overhead: Any | None = None,
        include_observed: bool = True,
    ) -> ContextWindowUsage:
        """Measure the complete provider-facing input against the active budget."""
        return measure_provider_prompt_usage(
            self._current_budget(),
            messages,
            prompt_overhead=prompt_overhead,
            observed_input_tokens=self._last_input_tokens if include_observed else None,
        )

    # -- decision -------------------------------------------------------------

    def should_compact(
        self,
        messages: List[Dict[str, Any]],
        *,
        prompt_overhead: Any | None = None,
    ) -> bool:
        """Return True when the messages are close enough to the limit."""
        usage = self.measure_usage(
            messages,
            prompt_overhead=prompt_overhead,
        )
        if usage.requires_compaction:
            logger.info(
                "[ContextCompactor] Token count %d >= threshold %d (window=%d), compaction needed",
                usage.estimated_tokens,
                usage.compaction_trigger_tokens,
                self.effective_window,
            )
        return usage.requires_compaction

    # -- compaction -----------------------------------------------------------

    async def compact(
        self,
        messages: List[Dict[str, Any]],
        *,
        reserved_input_tokens: int = 0,
        preserve_user_turns: bool = False,
        active_instruction_count: int = 1,
        decision: ModelDecision | None = None,
    ) -> CompactionResult:
        """Apply the same retention budget whether or not a summary can be produced."""
        budget = self._current_budget()
        capacity = budget.input_capacity - reserved_input_tokens
        boundary = build_runtime_message(
            ModelContextItemKind.COMPACTION_SUMMARY,
            "[context truncated] Older messages have been removed to stay "
            "within the context window. The most recent exchanges follow.",
        )
        older, recent = _partition_history(
            messages,
            preserve_user_turns=preserve_user_turns,
            active_instruction_count=active_instruction_count,
            tail_tokens=budget.recent_tail_tokens,
            message_capacity=capacity,
            boundary=boundary,
        )
        if not older:
            return self._retained(messages, messages if len(recent) == len(messages) else recent)
        summaries_only = all(
            infer_model_context_item_kind(m) == ModelContextItemKind.COMPACTION_SUMMARY for m in older
        )
        if summaries_only and estimate_message_tokens([*older, *recent]) <= capacity:
            return self._retained(messages, messages if len(older) + len(recent) == len(messages) else [*older, *recent])

        if not summaries_only and self._scenario_llm_pool is not None and not self._circuit_blocks_summary_attempt():
            try:
                result = await self._llm_compact(
                    messages, older, recent, message_capacity=capacity, decision=decision,
                )
                if result is not None:
                    return result
            except (CancellationRaised, RetractRaised):
                raise
            except TaskBudgetExceeded:
                logger.warning("[ContextCompactor] No task budget for summarization")
            except Exception:
                self._consecutive_failures += 1
                if self._consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                    self._circuit_opened_at = time.monotonic()
                await self._emit_event("context_compaction_failed", {
                    "consecutive_failures": self._consecutive_failures, "fallback": "retain_active_instructions",
                })
                logger.warning("[ContextCompactor] Summary failed (consecutive=%d)", self._consecutive_failures)
        truncated = [boundary, *recent]
        if estimate_message_tokens(truncated) > capacity >= estimate_message_tokens(messages):
            return self._retained(messages, messages)
        return self._retained(messages, truncated)

    def _retained(
        self, messages: list[dict[str, Any]], retained: list[dict[str, Any]],
    ) -> CompactionResult:
        changed = retained != messages
        if changed:
            self.invalidate_recorded_usage()
        return CompactionResult(
            compacted=changed,
            messages=retained if changed else messages,
            original_message_count=len(messages),
            kept_message_count=len(retained),
        )

    def _circuit_blocks_summary_attempt(self) -> bool:
        if self._consecutive_failures < _MAX_CONSECUTIVE_FAILURES:
            return False
        now = time.monotonic()
        if self._circuit_opened_at is None:
            self._circuit_opened_at = now
            return True
        if now - self._circuit_opened_at < _CIRCUIT_RETRY_SECONDS:
            return True
        logger.info(
            "[ContextCompactor] Summary circuit breaker retry window reached; attempting recovery"
        )
        return False

    # -- LLM-based compaction -------------------------------------------------

    async def _llm_compact(
        self,
        messages: List[Dict[str, Any]],
        older_messages: list[dict[str, Any]],
        recent_messages: list[dict[str, Any]],
        *,
        message_capacity: int,
        decision: ModelDecision | None = None,
    ) -> CompactionResult | None:
        """Summarize only the part not retained verbatim."""
        # Build human-readable conversation text for the summariser.
        conversation_text = compaction_prompt.render_summary_transcript(older_messages)
        user_prompt = compaction_prompt.USER_TEMPLATE.format(conversation_text=conversation_text)

        await self._emit_event(
            "context_compacting",
            {
                "older_message_count": len(older_messages),
                "recent_message_count": len(recent_messages),
                "estimated_tokens": estimate_message_tokens(older_messages),
            },
        )

        start = time.monotonic()
        await prepay_task_llm_calls()
        summary_text = await self._call_summariser(user_prompt, decision=decision)
        elapsed_ms = int((time.monotonic() - start) * 1000)

        boundary_message = build_runtime_message(
            ModelContextItemKind.COMPACTION_SUMMARY,
            "[context compacted] The earlier conversation has been summarised. "
            "Details below reflect the key context from the prior exchange.\n\n" + summary_text,
        )
        compacted_messages = [boundary_message] + recent_messages

        self._consecutive_failures = 0
        self._circuit_opened_at = None
        if estimate_message_tokens(compacted_messages) > message_capacity:
            return None
        self.invalidate_recorded_usage()

        await self._emit_event(
            "context_compacted",
            {
                "original_count": len(messages),
                "compacted_count": len(compacted_messages),
                "summary_length": len(summary_text),
                "elapsed_ms": elapsed_ms,
            },
        )

        logger.info(
            "[ContextCompactor] LLM compaction: %d → %d messages (%d ms)",
            len(messages),
            len(compacted_messages),
            elapsed_ms,
        )

        return CompactionResult(
            compacted=True,
            messages=compacted_messages,
            summary_text=summary_text,
            original_message_count=len(messages),
            kept_message_count=len(compacted_messages),
        )

    async def _call_summariser(self, user_prompt: str, *, decision: ModelDecision | None = None) -> str:
        """Call the CONTEXT_COMPACT scenario model to produce a summary."""
        resolved = self._resolve_summary_model()
        budget = build_context_window_budget(resolved.context)
        summary_output_tokens = resolve_cumulative_summary_output_tokens(
            resolve_summary_output_tokens(
                self._current_budget(),
                budget,
                profile=GENERAL_SUMMARY_OUTPUT_PROFILE,
            ),
            input_capacity=budget.input_capacity,
        )
        bridge = LLMProviderBridge(resolved.adapter, before_dispatch=self._before_dispatch)
        system_prompt = compaction_prompt.SYSTEM_PROMPT.format(
            max_summary_tokens=summary_output_tokens,
        )

        async def _call_chunk(request: SummaryChunkRequest) -> str:
            await reserve_task_llm_calls()
            logical = decision or ModelDecision(None, 0, 0, "context_compaction")
            async with logical.attempt(request_id=uuid4().hex, number=1) as fields:
                fields["chunk_index"] = request.index
                response: ProviderResponse = await run_interruptible(self._control, lambda: bridge.chat_response(
                    system_prompt=system_prompt,
                    messages=[{"role": "user", "content": request.prompt}],
                    max_tokens=summary_output_tokens,
                    temperature=0.2,
                    thinking_depth=ThinkingDepth.NONE,
                    event_context={
                        **fields,
                        "request_kind": "memory:context_compact",
                        "agent_id": "context_compactor",
                        "chunk_final": request.is_final,
                    },
                ))
                if self._before_dispatch:
                    await self._before_dispatch()
                attach_usage(fields, response.usage)
                return response.content.strip()

        summary = await generate_cumulative_summary(
            source_text=user_prompt,
            system_prompt=system_prompt,
            input_capacity=budget.input_capacity,
            build_prompt=compaction_prompt.build_cumulative_summary_prompt,
            call_chunk=_call_chunk,
        )
        if not summary:
            raise RuntimeError("Context compaction summary was empty")
        return summary

    def _resolve_summary_model(self) -> ResolvedModel:
        pool = self._scenario_llm_pool
        resolver = getattr(pool, "resolve", None)
        getter = getattr(pool, "get", None)
        for scenario in (LLMScenario.CONTEXT_COMPACT, LLMScenario.CORE):
            try:
                if callable(resolver):
                    return resolver(scenario)
                if callable(getter):
                    adapter = getter(scenario)
                    return ResolvedModel(
                        adapter=adapter,
                        context=unknown_model_context(adapter),
                    )
            except (ValueError, KeyError):
                if scenario == LLMScenario.CONTEXT_COMPACT:
                    logger.info(
                        "[ContextCompactor] CONTEXT_COMPACT scenario not configured, falling back to CORE"
                    )
                    continue
                raise
        raise ValueError("No model is configured for context compaction")

    # -- Rule-based fallback --------------------------------------------------

    async def _emit_event(self, stage: str, data: Dict[str, Any]) -> None:
        if self._on_event is not None:
            try:
                cb = self._on_event
                payload = {"stage": stage, **data}
                if callable(cb):
                    result = cb(payload)
                    if hasattr(result, "__await__"):
                        await result
            except Exception:
                logger.debug("[ContextCompactor] Event emission error", exc_info=True)

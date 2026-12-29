"""Shared batched understanding for L0 attention and interaction outcomes."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
import json
import math
import time
from typing import Any

from ..config.models import ThinkingDepth
from magi.core.logger import get_logger
from magi.llm.background_budget import BackgroundBudgetExceededError
from magi.core.model_priority import LLMRequestPriority
from magi.memory.chat_turn_links import ChatTurnLink
from magi.memory.post_turn_history import PostTurnHistory
from magi.memory.privacy_filter import is_local_llm_endpoint
from magi.memory.l0.attention import AttentionActionType, AttentionUpdateAction
from magi.memory.l0.attention_update_scheduler import (
    AttentionBatch,
)

from .interaction_analyzer import (
    DEFAULT_ANALYSIS,
    InteractionAnalysis,
    InteractionObservation,
    _ENGAGEMENT_MAP,
    _OUTCOME_MAP,
    _SATISFACTION_MAP,
    _compact_observation_args,
    _resolve_analysis_bridge,
    _with_memory_observations,
    parse_analysis,
)
from .interaction_observation_router import select_turn_observations
from .interaction_links import LINK_INSTRUCTIONS, LinkView, build_link_view

logger = get_logger(__name__)

_ALLOWED_OBSERVATION_KINDS = {
    "profile_signal",
    "task_preference",
    "persona_relationship_signal",
}
_TURN_INPUT_BUDGET_CHARS = 18_000
_MAX_USER_MESSAGE_CHARS = 1_600
_MAX_ASSISTANT_RESPONSE_CHARS = 2_000

_SYSTEM_PROMPT = """\
You update a personal desktop agent's short-term attention after accepted chat turns.
Return one JSON object only.

The result has:
- "turns": one analysis row for every supplied turn_id, preserving the input order.
- "attention_actions": a patch against the supplied current attention frame.
Copy IDs exactly, including all prefixes and suffixes. Never shorten or invent IDs.
Use exact keys: attention_actions entries need "action", "source_turn_ids" (current IDs only),
and "target_item_id" for non-add. memory_observations entries need {"kind":"...","arguments":{...}}.
Use only supplied milestone_conditions keys for milestone_keys. Omit when absent.

Each turn analysis row contains:
turn_id, sentiment (-1..1), engagement (none|low|medium|high|very_high),
complexity (0..1), outcome (success|partial|failure),
satisfaction (very_low|low|neutral|high|very_high),
optional trigger_type, milestone_keys, session_state_shift, and memory_observations.

session_state_shift is optional (omit or null for ordinary neutral chat). Emit
{"state_tag": "engaged"|"playful"|"gentle"|"guarded"|"focused", "reason": "<one brief sentence>", "ttl_turns": 1..3}
only when a clear conversational momentum shift should linger for the next 1-3 turns
(e.g. excited banter, comforting vulnerability, friction/boundary-setting, deep focus).

Memory observations are optional explicit durable evidence from the user's own words:
- profile_signal arguments: trait_family, trait_name, trait_value, evidence_text, confidence.
  Only preference_profile, routine_profile and state_profile. Omit identity, sensitive
  facts and communication instructions (including names and reply style).
- task_preference records a clear default for a recurring task or the explicit withdrawal of such a default.
  Skip temporary exceptions, reported speech, examples, prior successes, permissions and requests not to remember.
  Use these arguments: task_scope (short task name), dimension (only the name of the aspect explicitly
  named by the user, such as language or template, or "" if no aspect is named), operation ("set" for both
  positive and negative instructions, "withdraw" for explicit removal), evidence_text (entire user message),
  confidence. Copy task_scope, dimension and evidence_text verbatim in the user's original language.
  Use "withdraw" with an empty dimension for explicit removal of all defaults for one task.
  Only a complete, explicit owner statement can establish that scope. Never infer it from a missing dimension.
  Never invent or translate an aspect. A change of value does not change the aspect. Omit the attribute value.
- persona_relationship_signal arguments: signal_type ("trust_delta"|"milestone"|"turning_point"|"shared_norm"),
  optional milestone_key, trust_delta, category ("style"|"boundary"|"shared_moment"), norm_text,
  evidence_text, confidence
  Emit shared_norm only for interpersonal norms, explicit limits or shared conventions
  expressed by the user. Use boundary also for explicit exceptions, changes, revocations
  and limits scoped to today or the current chat. Do not infer permission from humor or silence.
  Copy the complete user message verbatim into both norm_text and evidence_text. Skip mixed
  topics, quotes, hypotheticals, ambiguous, single-reply or truncated messages. Keep all conditions.
  Reserve one shared_norm per qualifying turn independently of the batch budget. A boundary
  takes priority. Never also submit a relationship norm as a global profile or task preference.
Do not infer durable preferences from one-off wording. Emit at most three other observations across the batch.

Attention is not a transcript summary or a task list. It is the minimum state needed to
understand and naturally continue the next few turns. Supported kinds:
focus, situation, open_loop, active_object, constraint, consensus.

Supported attention actions:
- add: requires kind, a short neutral summary, and source_turn_ids.
- reinforce: targets an existing item_id; may refine its summary.
- resolve: targets an existing item_id that the exchange closed.
- supersede: targets an existing item_id and requires the replacement kind and summary.
- background: targets an existing item_id after a real topic shift.

Each action also carries salience (0..1), confidence (0..1), evidence_mode
(direct|inferred), source_turn_ids, optional entity_id, and optional task_id.

Rules:
- Do not copy a user's sentence verbatim into attention.
- Prefer direct evidence. Mark cautious interpretations as inferred.
- A task is only one possible open_loop.
- Tool execution details are not attention.
- Do not add durable facts merely because the assistant said them.
- A correction supersedes old attention; a resolved question is resolved.
- Do not background an item merely because one adjacent sentence is casual.
- Emit no action when the frame is already correct.
- Emit at most twelve attention actions.

Optional scheduling hint on the final turn row only: set "memory_processing_priority"
to "interactive" if the user explicitly sets, changes, confirms or retracts their own
lasting preference (including address or reply style), or asks to remember a personal
fact. Omit for quotes, examples, questions about existing memory, one-off requests,
third parties, casual chat or uncertainty. This hint supplies no memory evidence.
"""


_PRIVATE_FEEDBACK_GUIDANCE = """
A turn marked relationship_feedback is a private request to this persona. Only propose
a shared_norm if the full user statement specifies a self-contained way to interact.
Do not infer a rule from complaints, approval, ambiguous references or proposed persona edits.
Do not use this turn for other observations, milestones, attention or links.
"""


@dataclass(frozen=True, slots=True)
class BatchInteractionAnalysis:
    """Validated output of one shared batch-understanding call."""

    turn_analyses: dict[str, InteractionAnalysis]
    attention_actions: tuple[AttentionUpdateAction, ...]
    # A wake-up opportunity for this analysis only, excluded from durable effects.
    interactive_turn_id: str | None = None
    chat_links: tuple[ChatTurnLink, ...] = ()


async def analyze_interaction_batch(
    batch: AttentionBatch,
    *,
    current_attention: list[dict[str, Any]],
    stp_rules: list[dict[str, str]] | None = None,
    milestone_conditions: dict[str, str] | None = None,
    history: PostTurnHistory | None = None,
) -> BatchInteractionAnalysis | None:
    """Analyze accepted turns and one attention delta with a single LLM call."""

    if not batch:
        return None
    bridge = _resolve_analysis_bridge()
    if bridge is None:
        return None

    view = None
    recheck = None
    if history is not None:
        adapter = bridge.llm
        local = not getattr(adapter, "is_plugin_provider", False) and is_local_llm_endpoint(
            getattr(adapter, "base_url", None)
        )
        view = build_link_view(history, local=local)
        if view and view.targets and history.recheck:
            recheck = partial(history.recheck, local, frozenset(view.targets.values()))
    prompt = _build_batch_prompt(
        batch,
        current_attention=current_attention,
        stp_rules=stp_rules,
        milestone_conditions=milestone_conditions,
        link_view=view,
    )
    started_at = time.monotonic()
    try:
        raw = await bridge.chat(
            system_prompt=(
                _SYSTEM_PROMPT + (LINK_INSTRUCTIONS if view else "")
                + (_PRIVATE_FEEDBACK_GUIDANCE if any(turn.relationship_feedback for turn in batch) else "")
            ),
            messages=[{"role": "user", "content": prompt}],
            max_tokens=8_192,
            temperature=0.1,
            json_mode=True,
            thinking_depth=ThinkingDepth.NONE,
            before_dispatch=recheck,
            priority=LLMRequestPriority.MEDIUM,
            event_context={
                "request_kind": "memory:shared_post_turn_understanding",
                "agent_id": "memory:l0_attention_updater",
            },
        )
        if recheck:
            await recheck()
        parsed = parse_interaction_batch(
            raw,
            batch=batch,
            current_attention=current_attention,
            stp_rules=stp_rules,
            require_complete=True,
            milestone_conditions=milestone_conditions,
            link_view=view,
        )
    except BackgroundBudgetExceededError:
        raise
    except Exception:
        logger.warning(
            "Shared post-turn understanding failed",
            elapsed_ms=(time.monotonic() - started_at) * 1000,
            exc_info=True,
        )
        return None
    if parsed is None:
        logger.warning(
            "Shared post-turn understanding returned an invalid payload",
            elapsed_ms=(time.monotonic() - started_at) * 1000,
        )
        return None
    logger.info(
        "Shared post-turn understanding completed",
        elapsed_ms=(time.monotonic() - started_at) * 1000,
        turn_count=len(batch),
        attention_action_count=len(parsed.attention_actions),
        interactive_hint=parsed.interactive_turn_id is not None,
    )
    return parsed


def _valid_model_turn(row: Any, turn_id: str) -> bool:
    if not isinstance(row, dict) or row.get("turn_id") != turn_id:
        return False
    for key, choices in (
        ("engagement", _ENGAGEMENT_MAP),
        ("outcome", _OUTCOME_MAP),
        ("satisfaction", _SATISFACTION_MAP),
    ):
        value = row.get(key)
        if not isinstance(value, str) or value not in choices:
            return False
    for key, minimum in (("sentiment", -1), ("complexity", 0)):
        number = row.get(key)
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not minimum <= number <= 1:
            return False
    return True


def parse_interaction_batch(
    raw: str,
    *,
    batch: AttentionBatch,
    current_attention: list[dict[str, Any]],
    stp_rules: list[dict[str, str]] | None = None,
    require_complete: bool = False,
    milestone_conditions: dict[str, str] | None = None,
    link_view: LinkView | None = None,
) -> BatchInteractionAnalysis | None:
    """Parse and constrain one untrusted shared-understanding response."""

    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("turns"), list):
        return None

    allowed_turn_ids = tuple(turn.turn_id for turn in batch)
    allowed_turn_set = set(allowed_turn_ids)
    rows = payload["turns"]
    if require_complete and (
        len(rows) != len(allowed_turn_ids)
        or len(allowed_turn_set) != len(allowed_turn_ids)
        or not all(_valid_model_turn(row, uid) for row, uid in zip(rows, allowed_turn_ids, strict=True))
    ):
        # Let the outbox retry. A missing row must not earn a successful interaction.
        logger.warning("Invalid shared analysis turn binding or required fields", turn_count=len(batch))
        return None
    analyses: dict[str, InteractionAnalysis] = {}
    user_messages = {turn.turn_id: turn.user_message for turn in batch}
    private = {turn.turn_id for turn in batch if turn.relationship_feedback}
    ordinary_budget = 3
    total_observations = 0
    proposed_observations = 0
    for row in payload["turns"]:
        if not isinstance(row, dict):
            continue
        turn_id = str(row.get("turn_id") or "").strip()
        if turn_id not in allowed_turn_set or turn_id in analyses:
            continue
        analysis = parse_analysis(json.dumps(row), stp_rules=stp_rules)
        if require_complete:
            analysis = replace(
                analysis,
                milestone_keys=[key for key in analysis.milestone_keys if key in (milestone_conditions or {})],
            )
        observations: list[InteractionObservation] = []
        raw_observations = row.get("memory_observations")
        if not isinstance(raw_observations, list):
            raw_observations = []
        proposed_observations += len(raw_observations)
        for observation in raw_observations:
            if not isinstance(observation, dict):
                continue
            kind = str(observation.get("kind") or "").strip()
            arguments = observation.get("arguments")
            if kind not in _ALLOWED_OBSERVATION_KINDS or not isinstance(arguments, dict):
                continue
            observations.append(
                InteractionObservation(
                    kind=kind,
                    arguments=_compact_observation_args(arguments, task_rule=kind == "task_preference"),
                )
            )
        observations = select_turn_observations(
            observations, user_message=user_messages[turn_id], ordinary_budget=ordinary_budget,
            relationship_feedback=turn_id in private,
        )
        ordinary_budget -= sum(not item.is_shared_norm for item in observations)
        total_observations += len(observations)
        if (
            row.get("engagement") == analysis.engagement.value
            or row.get("outcome") == analysis.outcome_str
            or row.get("satisfaction") == analysis.satisfaction.value
            or any(
                isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)
                for value in (row.get("sentiment"), row.get("complexity"))
            )
            or observations or analysis.trigger_type or analysis.milestone_keys or analysis.session_state_shift
        ):
            analyses[turn_id] = _with_memory_observations(analysis, observations)

    existing_ids = {
        str(item.get("item_id") or "").strip()
        for item in current_attention
        if str(item.get("item_id") or "").strip()
    }
    actions: list[AttentionUpdateAction] = []
    raw_actions = payload.get("attention_actions", [])
    if isinstance(raw_actions, list):
        for raw_action in raw_actions[:12]:
            if not isinstance(raw_action, dict):
                continue
            if require_complete:
                sources = raw_action.get("source_turn_ids")
                if not isinstance(sources, list) or not sources or not all(
                    isinstance(source, str) and source in allowed_turn_set for source in sources
                ):
                    # Removing a historical alias would incorrectly reattribute a mixed patch.
                    continue
            action = AttentionUpdateAction.from_payload(
                raw_action,
                allowed_turn_ids=allowed_turn_ids,
            )
            if action is None:
                continue
            if (
                action.action is not AttentionActionType.ADD
                and str(action.target_item_id or "") not in existing_ids
            ):
                continue
            if not action.source_turn_ids:
                continue
            actions.append(action)

    if not analyses and not actions:
        return None
    proposed_actions = len(raw_actions) if isinstance(raw_actions, list) else 0
    if require_complete and (
        not isinstance(raw_actions, list) or proposed_actions != len(actions)
        or proposed_observations != total_observations
    ):
        logger.warning(
            "Discarded invalid or excess post-turn effects",
            proposed_actions=proposed_actions, accepted_actions=len(actions),
            proposed_observations=proposed_observations, accepted_observations=total_observations,
        )
    interactive_turn_id = None
    if (
        allowed_turn_ids
        and allowed_turn_ids[-1] in analyses
        and len(rows) == len(allowed_turn_set) == len(allowed_turn_ids)
        and all(
            isinstance(row, dict) and row.get("turn_id") == turn_id
            for row, turn_id in zip(rows, allowed_turn_ids, strict=True)
        )
        and rows[-1].get("memory_processing_priority") == "interactive"
    ):
        interactive_turn_id = allowed_turn_ids[-1]
    for turn_id in allowed_turn_ids:
        analyses.setdefault(turn_id, DEFAULT_ANALYSIS)

    return BatchInteractionAnalysis(
        turn_analyses=analyses,
        attention_actions=tuple(actions),
        interactive_turn_id=interactive_turn_id,
        chat_links=link_view.resolve(rows, batch, _batch_excerpts(batch)) if require_complete and link_view else (),
    )


def _build_batch_prompt(
    batch: AttentionBatch,
    *,
    current_attention: list[dict[str, Any]],
    stp_rules: list[dict[str, str]] | None,
    milestone_conditions: dict[str, str] | None,
    link_view: LinkView | None = None,
) -> str:
    payload = {
        "current_attention": [
            {
                "item_id": item.get("item_id"),
                "kind": item.get("kind"),
                "summary": item.get("summary"),
                "status": item.get("status"),
                "salience": item.get("salience"),
                "confidence": item.get("confidence"),
                "evidence_mode": item.get("evidence_mode"),
                "entity_id": item.get("entity_id"),
                "task_id": item.get("task_id"),
            }
            for item in current_attention[:24]
        ],
        "turns": _batch_excerpts(batch),
        "persona_trigger_rules": list(stp_rules or []),
        "milestone_conditions": dict(milestone_conditions or {}),
    }
    if link_view is not None:
        payload["Earlier"] = link_view.earlier
    return json.dumps(payload, ensure_ascii=False)


def _batch_excerpts(batch: AttentionBatch) -> list[dict[str, str]]:
    per_turn_budget = max(
        400,
        min(
            _MAX_USER_MESSAGE_CHARS + _MAX_ASSISTANT_RESPONSE_CHARS,
            _TURN_INPUT_BUDGET_CHARS // max(1, len(batch)),
        ),
    )
    user_budget = min(
        _MAX_USER_MESSAGE_CHARS,
        max(160, int(per_turn_budget * 0.45)),
    )
    response_budget = min(
        _MAX_ASSISTANT_RESPONSE_CHARS,
        max(200, per_turn_budget - user_budget),
    )
    return [
        {
            "turn_id": turn.turn_id,
            "user_message": _truncate_for_batch(turn.user_message, user_budget),
            "assistant_response": _truncate_for_batch(turn.assistant_response, response_budget),
            **({"relationship_feedback": "true"} if turn.relationship_feedback else {}),
        }
        for turn in batch
    ]


def _truncate_for_batch(value: str, limit: int) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    marker = "\n...[middle omitted]...\n"
    available = max(0, limit - len(marker))
    head = available // 2
    tail = available - head
    return f"{text[:head]}{marker}{text[-tail:] if tail else ''}"


__all__ = [
    "BatchInteractionAnalysis",
    "analyze_interaction_batch",
    "parse_interaction_batch",
]

"""Route post-turn observer memory candidates into owned stores."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Iterable

from ..events.reply_feedback import is_local_reply_critique
from ..memory.authorship import HistoryDocumentSpanKind, classify_history_document_spans
from .growth_norms import ALLOWED_NORM_CATEGORIES, MAX_NORM_CONTENT_CHARS
from .interaction_analyzer import InteractionObservation
from .relationship_boundaries import norm_duration


def select_turn_observations(
    observations: Iterable[InteractionObservation], *, user_message: str, ordinary_budget: int,
    relationship_feedback: bool = False,
) -> list[InteractionObservation]:
    """Reserve one whole-utterance slot per turn, also when replaying a frozen batch."""
    message = user_message.strip()
    if (
        not 0 < len(message) <= MAX_NORM_CONTENT_CHARS
        or not any(c.isalnum() for c in message)
        or _LEARNING_VETO.search(message)
        or (not relationship_feedback and is_local_reply_critique(message))
        or any(
            span.kind is not HistoryDocumentSpanKind.AUTHOR_PROSE
            for span in classify_history_document_spans(user_message)
        )
    ):
        return []
    ordinary: list[InteractionObservation] = []
    norm = None
    for item in observations:
        args = item.arguments
        confidence = args.get("confidence")
        if (
            args.get("evidence_text") != message
            or isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.65 <= confidence <= 1
        ):
            continue
        if not item.is_shared_norm:
            if relationship_feedback or len(ordinary) >= ordinary_budget:
                continue
            if item.kind == "task_preference" or (
                item.kind == "persona_relationship_signal"
                and args.get("signal_type") in ("trust_delta", "turning_point", "milestone")
            ):
                ordinary.append(item)
            continue
        category = _text(args.get("category")).casefold()
        if (
            category not in ALLOWED_NORM_CATEGORIES
            or args.keys() != {"signal_type", "category", "duration", "evidence_text", "confidence"}
            or args.get("duration") != norm_duration(message)
        ):
            continue
        if norm is None or category == "boundary":
            norm = item
    if norm is None:
        return ordinary
    # A relationship-specific convention is not a global user trait or a task preference.
    return [norm, *(item for item in ordinary if item.kind == "persona_relationship_signal")]


async def apply_interaction_observations(
    *,
    observations: Iterable[InteractionObservation],
    outcome_id: str,
    user_id: str,
    user_message: str,
    unified_memory: Any,
    self_memory: Any,
    persona_id: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    source_event_ids: Iterable[str] = (),
    accepted_at: float | None = None,
    relationship_feedback: bool = False,
    before_effect: Callable[[], Awaitable[None]] | None = None,
) -> bool:
    """Apply validated observer candidates to the stores that own them."""
    normalized_user_id = str(user_id or "").strip()
    if not normalized_user_id:
        return False
    normalized_source_event_ids = tuple(
        item for item in (str(val or "").strip() for val in source_event_ids) if item
    )

    updated = False
    if relationship_feedback and not persona_id:
        return False
    selected = select_turn_observations(
        observations or (), user_message=user_message, ordinary_budget=3, relationship_feedback=relationship_feedback,
    )
    for index, observation in enumerate(selected):
        if before_effect is not None:
            await before_effect()
        if observation.kind == "task_preference":
            updated = await _apply_task_preference(
                observation=observation, unified_memory=unified_memory,
                user_message=user_message, user_id=normalized_user_id,
                persona_id=persona_id, session_id=session_id, turn_id=turn_id,
                source_event_ids=normalized_source_event_ids, accepted_at=accepted_at,
                effect_key=json.dumps([outcome_id, index, "task_preference"]),
            ) or updated
        elif observation.kind == "persona_relationship_signal":
            updated = await _apply_persona_relationship_signal(
                observation=observation, self_memory=self_memory,
                user_id=normalized_user_id, persona_id=persona_id, session_id=session_id, turn_id=turn_id,
                source_event_ids=normalized_source_event_ids, accepted_at=accepted_at,
                outcome_id=outcome_id, effect_id=str(index), relationship_feedback=relationship_feedback,
            ) or updated
    return updated


_WITHDRAW_REQUEST = re.compile(
    r"撤回|撤销|取消|不再沿用|清除|重置|删除|不再要求|不再默认|"
    r"\b(?:withdraw|revoke|remove|clear|reset|drop|stop using|no longer apply)\b", re.I,
)
_LEARNING_VETO = re.compile(
    r"(?:不要|别|不用|无需)(?:再)?(?:记住|记下|记录|保存|学习|把.+记)|"
    r"\b(?:never|do not|don't|don’t) (?:remember|save|record|store|learn)\b", re.I,
)


def _task_withdrawal(message: str, scope: str, aspect: str) -> tuple[str, str | tuple[str, ...]] | None:
    """The user's whole statement determines the withdrawal boundary."""
    task = re.escape(scope)
    verb = r"(?:撤回|撤销|取消|清除|删除|重置|不再沿用)"
    noun = r"(?:默认设置|默认值|默认要求|默认偏好|偏好设置|设置|偏好|要求|规则|习惯)"
    zh = rf"(?:请(?:你)?|麻烦你?)?(?:帮我)?{verb}\s*"
    en = r"(?:please )?(?:withdraw|revoke|remove|clear|reset|drop|stop using|no longer apply) "
    defaults = r"(?:default settings|defaults|preferences|rules)"
    text = message.rstrip(".。!！").strip()
    if re.fullmatch(
        rf"{zh}(?:{task}的?(?:全部|所有|一切){noun}|(?:全部|所有|一切)(?:关于)?{task}的?{noun})"
        rf"|{en}all (?:my |the )?(?:{task} {defaults}|{defaults} for (?:my |the )?{task})",
        text, re.I,
    ):
        return "withdraw_scope", ""
    enumeration = re.fullmatch(
        rf"{zh}{task}的?(?P<names>[\w、]+?(?:和|与|、|以及)[\w、]+?)的?(?:两个|两项)?{noun}", text,
    )
    if enumeration:
        names = tuple(re.split(r"和|与|、|以及", enumeration["names"]))
        if aspect and aspect not in names:
            return None
        return "withdraw", names
    # A targeted command may be delivered before the corresponding set.
    # Preserve a verbatim aspect so its version survives that reordering.
    targeted = re.fullmatch(rf"{zh}{task}的?(?P<name>[^，,。;；]*?)的?{noun}", text)
    if targeted:
        name = (targeted["name"] or "").strip()
        if aspect and name != aspect:
            return None
        if re.search(r"和|与|及|、|所有|全部|除了|保留", name):
            return None
        return "withdraw", name or aspect
    if aspect:
        target = re.escape(aspect)
        if re.fullmatch(
            rf"{en}(?:my |the )?(?:{task} {target}|{target} for {task})(?: defaults?| preferences?| rules?)?"
            rf"|(?:请)?(?:不再要求|不再默认){task}的?{target}(?:的?{noun})?",
            text, re.I,
        ):
            return "withdraw", aspect
    return None


async def _apply_task_preference(
    *,
    observation: InteractionObservation,
    unified_memory: Any,
    user_message: str,
    user_id: str,
    persona_id: str | None,
    session_id: str | None,
    turn_id: str | None,
    source_event_ids: tuple[str, ...],
    accepted_at: float | None,
    effect_key: str,
) -> bool:
    l4 = getattr(unified_memory, "l4", None)
    if l4 is None or not persona_id or not turn_id or not accepted_at:
        return False
    args = observation.arguments
    scope, aspect = args.get("task_scope"), args.get("dimension")
    operation, confidence = args.get("operation"), args.get("confidence")
    message = user_message.strip()
    if (
        not isinstance(scope, str) or sum(c.isalnum() for c in scope) < 2
        or not isinstance(aspect, str) or scope not in message or aspect not in message
    ):
        return False
    # The observer locates the task and aspect, never the new value or its sign.
    # Only a complete user statement can become a reusable instruction.
    if operation == "withdraw":
        withdrawal = _task_withdrawal(message, scope, aspect)
        if withdrawal is None:
            return False
        operation, aspect = withdrawal
    elif operation != "set" or _WITHDRAW_REQUEST.search(message):
        # A possible removal cannot overwrite the current rule as a new default.
        return False
    return bool(
        await l4.record_task_preference(
            user_id=user_id, persona_id=persona_id, task_category="general",
            task_scope=scope, dimension=aspect, preference=message, operation=operation,
            confidence=confidence, turn_id=turn_id, source_event_ids=source_event_ids,
            session_id=_text(session_id), accepted_at=accepted_at, post_turn_effect_key=effect_key,
        )
    )


async def _apply_persona_relationship_signal(
    *,
    observation: InteractionObservation,
    self_memory: Any,
    user_id: str,
    persona_id: str | None,
    session_id: str | None,
    turn_id: str | None,
    source_event_ids: tuple[str, ...],
    accepted_at: float | None,
    outcome_id: str,
    effect_id: str,
    relationship_feedback: bool,
) -> bool:
    if self_memory is None or not hasattr(self_memory, "record_observer_relationship_signal"):
        return False
    args = observation.arguments
    signal_type = _text(args.get("signal_type"))
    delta = args.get("trust_delta", 0.0)
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not -1 <= delta <= 1:
        return False
    kwargs: dict[str, Any] = {
        "user_id": user_id,
        "persona_id": persona_id,
        "signal_type": signal_type,
        "milestone_key": _text(args.get("milestone_key")),
        "trust_delta": max(-0.2, min(0.2, delta)),
        "category": _text(args.get("category")),
        "evidence_text": args["evidence_text"],
        "confidence": args["confidence"],
        "turn_id": _text(turn_id),
        "session_id": _text(session_id),
        "outcome_id": outcome_id,
        "effect_id": effect_id,
    }
    if signal_type.casefold() == "shared_norm" and accepted_at is not None:
        kwargs["accepted_at"] = accepted_at
    if relationship_feedback:
        kwargs["private_only"] = True
    if source_event_ids:
        kwargs["source_event_ids"] = source_event_ids
    return bool(await self_memory.record_observer_relationship_signal(**kwargs))


def _text(value: Any) -> str:
    return str(value or "").strip()

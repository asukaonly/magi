"""Route post-turn observer memory candidates into owned stores."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, Iterable

from ..events.reply_feedback import excludes_durable_feedback, is_local_reply_critique, is_single_turn_request
from ..memory.l2.profile_protection import requires_profile_confirmation
from .growth_norms import ALLOWED_NORM_CATEGORIES, MAX_NORM_CONTENT_CHARS
from .interaction_analyzer import InteractionObservation
from .relationship_boundaries import is_boundary_request

_PROFILE_FAMILIES = {
    "preference_profile",
    "routine_profile",
    "state_profile",
}

# After the observer nominates a norm, require a durable request or an explicit
# shared convention in the source itself. Unrecognized wording can be skipped.
_DURABLE_NORM_CUE = re.compile(
    r"以后|今后|平时|每次|通常|只在|除非|我(?:更?喜欢|不喜欢|偏好|习惯|不希望)|"
    r"别再|不要再|别拿|不要拿|我们(?:约定|的暗号|的梗)|就叫它|"
    r"\b(?:always|never|usually|whenever|only when|unless|from now on|in future|"
    r"i (?:prefer|like|dislike)|our (?:rule|running joke|code word)|let['’]s call)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_NORM = re.compile(
    r"[?？“”「」『』\"]|(?<!\w)['‘]|['’](?!\w)|"
    r"(?:假如|假设|比如|举例|不是让你|(?:他|她|别人|朋友|同事|我爸|我妈|老板)说|就这一次|仅限这次)|"
    r"\b(?:what if|suppose|for example|just this once|(?:he|she|they) (?:said|says)|didn['’]t mean)\b",
    re.IGNORECASE,
)


_DIRECT_RELATIONSHIP_REQUEST = re.compile(
    r"请|希望你|跟我|陪我|让我|听我|叫我|喊我|告诉我|先说|先问|先听|提醒我|"
    r"\b(?:please|i want you to|let me|call me|ask me|tell me|listen to me)\b", re.I,
)


def select_turn_observations(
    observations: Iterable[InteractionObservation], *, user_message: str, ordinary_budget: int,
    relationship_feedback: bool = False,
) -> list[InteractionObservation]:
    """Reserve one whole-utterance slot per turn, also when replaying a frozen batch."""
    if is_local_reply_critique(user_message):
        return []
    ordinary: list[InteractionObservation] = []
    norm = None
    for item in observations:
        args = item.arguments
        if not item.is_shared_norm:
            if not relationship_feedback and len(ordinary) < ordinary_budget:
                ordinary.append(item)
            continue
        category = _text(args.get("category")).casefold()
        confidence = args.get("confidence")
        if (
            category not in ALLOWED_NORM_CATEGORIES
            or isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.65 <= confidence <= 1
            or not _is_norm_grounded(
                norm_text=_text(args.get("norm_text")), evidence_text=_text(args.get("evidence_text")),
                user_message=user_message, relationship_feedback=relationship_feedback,
            )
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
        if observation.kind == "profile_signal":
            updated = await _apply_profile_signal(
                observation=observation, user_id=normalized_user_id,
                user_message=user_message, unified_memory=unified_memory, turn_id=turn_id,
                effect_key=json.dumps([outcome_id, index, "profile_signal"]),
            ) or updated
        elif observation.kind == "task_preference":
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
                user_message=user_message, user_id=normalized_user_id,
                persona_id=persona_id, session_id=session_id, turn_id=turn_id,
                source_event_ids=normalized_source_event_ids, accepted_at=accepted_at,
                outcome_id=outcome_id, effect_id=str(index), relationship_feedback=relationship_feedback,
            ) or updated
    return updated


async def _apply_profile_signal(
    *,
    observation: InteractionObservation,
    user_id: str,
    user_message: str,
    unified_memory: Any,
    turn_id: str | None,
    effect_key: str,
) -> bool:
    l2 = getattr(unified_memory, "l2", None) if unified_memory is not None else None
    if l2 is None or not hasattr(l2, "upsert_assertion_candidate"):
        return False

    args = observation.arguments or {}
    trait_family = _text(args.get("trait_family")).casefold()
    trait_name = _text(args.get("trait_name"))
    trait_value = _text(args.get("trait_value"))
    evidence_text = _text(args.get("evidence_text"))
    confidence = _clamp_float(args.get("confidence"), default=0.0)

    # Identity and communication choices require the L2 Claim's authored
    # event, semantic review and lifecycle checks. A turn ID cannot grant them.
    if trait_family not in _PROFILE_FAMILIES or requires_profile_confirmation(trait_name.casefold()):
        return False
    if not trait_name or not trait_value or not evidence_text:
        return False
    if confidence < 0.65:
        return False
    if not _is_grounded_in_user_message(evidence_text, user_message):
        return False

    now = time.time()
    evidence_id = _text(turn_id)
    candidate = {
        "entity_id": f"user:{user_id}",
        "entity_type": "user",
        "trait_family": trait_family,
        "trait_name": trait_name,
        "trait_value": trait_value,
        "confidence_score": confidence,
        "evidence_events": [evidence_id] if evidence_id else [],
        "volatility_index": 0.25 if trait_family != "state_profile" else 0.65,
        "source_domain": "conversation",
        "inference_depth": "explicit",
        "validation_state": "tentative",
        "first_inferred_at": now,
        "last_validated_at": now,
        "target_entity_id": "",
        "target_entity_type": "",
        "target_scope": "global",
        "temporal_scope": "momentary" if trait_family == "state_profile" else "stable",
        "decay_policy": None,
        "decay_anchor_at": now,
        "context_ref_id": evidence_id,
        "expires_at": None,
        "memory_subdomain": "state" if trait_family == "state_profile" else "semantic",
        "natural_summary": evidence_text[:500],
    }
    await l2.upsert_assertion_candidate(candidate, post_turn_effect_key=effect_key)
    return True


_TASK_DEFAULT = re.compile(
    r"以后|今后|从现在起|每次|默认|我(?:更?喜欢|不喜欢|偏好|习惯|不希望)|别再|不要再|"
    r"\b(?:always|never|whenever|from now on|in (?:the )?future|by default|i (?:prefer|like|dislike))\b", re.I,
)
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
        not isinstance(scope, str) or not _has_meaningful_evidence(_compact_for_match(scope))
        or not isinstance(aspect, str) or scope not in message or aspect not in message
        or not 0 < len(message) <= MAX_NORM_CONTENT_CHARS or args.get("evidence_text") != message
        or isinstance(confidence, bool) or not isinstance(confidence, (int, float))
        or not 0.65 <= confidence <= 1
        or _AMBIGUOUS_NORM.search(message) or excludes_durable_feedback(message)
        or _LEARNING_VETO.search(message)
    ):
        return False
    # The observer locates the task and aspect, never the new value or its sign.
    # Only a complete user statement can become a reusable instruction.
    if _WITHDRAW_REQUEST.search(message):
        if operation != "withdraw":
            return False
        withdrawal = _task_withdrawal(message, scope, aspect)
        if withdrawal is None:
            return False
        operation, aspect = withdrawal
    elif operation != "set" or not _TASK_DEFAULT.search(message):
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
    user_message: str,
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
    args = observation.arguments or {}
    confidence = _clamp_float(args.get("confidence"), default=0.0)
    if confidence < 0.65:
        return False
    evidence_text = _text(args.get("evidence_text"))
    if not _is_grounded_in_user_message(evidence_text, user_message):
        return False
    signal_type = _text(args.get("signal_type")) or "boundary"
    norm_text = _text(args.get("norm_text"))
    if signal_type.casefold() == "shared_norm" and not _is_norm_grounded(
        norm_text=norm_text,
        evidence_text=evidence_text,
        user_message=user_message, relationship_feedback=relationship_feedback,
    ):
        return False

    kwargs: dict[str, Any] = {
        "user_id": user_id,
        "persona_id": persona_id,
        "signal_type": signal_type,
        "milestone_key": _text(args.get("milestone_key")),
        "trust_delta": _clamp_float(args.get("trust_delta"), default=0.0, low=-0.2, high=0.2),
        "category": _text(args.get("category")),
        "norm_text": norm_text,
        "evidence_text": evidence_text,
        "confidence": confidence,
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


def _is_grounded_in_user_message(evidence_text: str, user_message: str) -> bool:
    """Require evidence_text to be a substantive substring of the user's own message."""
    evidence = _compact_for_match(evidence_text)
    message = _compact_for_match(user_message)
    if not evidence or not message:
        return False
    if not _has_meaningful_evidence(evidence):
        return False
    return evidence in message


def _has_meaningful_evidence(compact_evidence: str) -> bool:
    """Reject trivial one-character or punctuation-only acknowledgements."""
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", compact_evidence)
    if len(cjk_chars) >= 2:
        return True
    alnum_chars = re.findall(r"[a-z0-9]", compact_evidence)
    return len(alnum_chars) >= 4


def _is_norm_grounded(
    *, norm_text: str, evidence_text: str, user_message: str, relationship_feedback: bool = False,
) -> bool:
    """Only admit a complete, unambiguous utterance that fits the durable norm."""
    message = user_message.strip()
    return (
        0 < len(message) <= MAX_NORM_CONTENT_CHARS
        and _has_meaningful_evidence(_compact_for_match(message))
        and evidence_text.strip() == message
        and (not norm_text or norm_text.strip() == message)
        and (
            bool(_DURABLE_NORM_CUE.search(message)) or is_boundary_request(message)
            or (relationship_feedback and bool(_DIRECT_RELATIONSHIP_REQUEST.search(message)))
        )
        and not (excludes_durable_feedback(message) if relationship_feedback else is_single_turn_request(message))
        and not _AMBIGUOUS_NORM.search(message)
    )


def _compact_for_match(value: str) -> str:
    return "".join(str(value or "").split()).casefold()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _clamp_float(
    value: Any,
    *,
    default: float,
    low: float = 0.0,
    high: float = 1.0,
) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))

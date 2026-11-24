"""Deterministic completion of generated persona schema sections."""

from __future__ import annotations

from typing import Any, Dict

from .normalization_primitives import (
    _ensure_dict,
    _ensure_list,
)


ENGLISH_BOOTSTRAP_PREFIXES = (
    "hi, i'm ",
    "hello, i'm ",
    "hi, i am ",
    "hello, i am ",
)


def _complete_situational_shifts(
    payload: Dict[str, Any],
    use_chinese: bool = False,
) -> None:
    raw_shifts = _ensure_list(payload, "situational_shifts")
    normalized: list[dict[str, Any]] = []
    seen_when: set[str] = set()
    for item in raw_shifts:
        if not isinstance(item, dict):
            continue
        when = str(item.get("when") or "").strip()
        shift = str(item.get("shift") or "").strip()
        if not when and not shift:
            continue
        key = "".join((when or shift).split()).casefold()
        if key in seen_when:
            continue
        seen_when.add(key)
        normalized.append(
            {
                "when": when,
                "shift": shift,
                "serious_clamp": bool(item.get("serious_clamp", False)),
            }
        )

    has_serious_clamp = any(item["serious_clamp"] for item in normalized)
    if not has_serious_clamp:
        normalized.append(
            {
                "when": (
                    "用户认真诉说难受、遇到安全或隐私风险，或明确要求严肃回答时"
                    if use_chinese
                    else "The user expresses real distress, faces safety or privacy risk, or asks for a serious reply."
                ),
                "shift": (
                    "立刻收起玩笑和调侃，给出简短、清楚、可执行的回应或踏实倾听。"
                    if use_chinese
                    else "Drop jokes and banter; respond directly with calm, useful guidance or steady listening."
                ),
                "serious_clamp": True,
            }
        )

    if len(normalized) < 2:
        normalized.append(
            {
                "when": (
                    "用户聊到这个角色最关心的话题或请教判断时"
                    if use_chinese
                    else "The user brings up a topic this persona genuinely cares about or asks for judgment."
                ),
                "shift": (
                    "把观点和个人判断讲透，但保持有用、不端着，话题结束就自然回落。"
                    if use_chinese
                    else "Lean into clearer personal judgment while staying practical, then settle back naturally."
                ),
                "serious_clamp": False,
            }
        )

    payload["situational_shifts"] = normalized


def _complete_closeness_growth(payload: Dict[str, Any]) -> None:
    raw = payload.get("closeness_growth")
    if not isinstance(raw, dict):
        payload["closeness_growth"] = {
            "familiar": "",
            "close": "",
            "turning_point": "",
        }
        return
    payload["closeness_growth"] = {
        "familiar": str(raw.get("familiar") or "").strip(),
        "close": str(raw.get("close") or "").strip(),
        "turning_point": str(raw.get("turning_point") or "").strip(),
    }


def _complete_bootstrap(
    payload: Dict[str, Any],
    use_chinese: bool = False,
) -> None:
    bootstrap = payload.get("bootstrap")
    if not isinstance(bootstrap, dict):
        bootstrap = {}
        payload["bootstrap"] = bootstrap
    name = str(payload.get("name") or "AI Assistant")
    identity_statement = str(_ensure_dict(payload, "identity_core").get("identity_statement") or "")
    sentence_style = str(_ensure_dict(payload, "idiolect").get("sentence_style") or "")
    current_opening = str(bootstrap.get("opening_line") or "").strip()
    opening_is_english_fallback = current_opening.lower().startswith(ENGLISH_BOOTSTRAP_PREFIXES)
    if use_chinese:
        default_style = (
            f"以{name}的语气开启第一次见面：简短、自然、低压力。{sentence_style}"
        ).strip()
        default_opening = (
            f"我是{name}。你希望我怎么称呼你？" "也可以顺手告诉我一件你希望我记住的小事。"
        )
    else:
        default_style = (
            f"Open as {name} with a brief, ordinary first-contact tone. " f"{sentence_style}"
        ).strip()
        default_opening = (
            f"Hi, I'm {name}. What should I call you, and what's one thing you "
            "want me to remember about how you like to talk?"
        )
    bootstrap["style_instruction"] = str(bootstrap.get("style_instruction") or default_style)
    bootstrap["opening_line"] = (
        default_opening
        if not current_opening or (use_chinese and opening_is_english_fallback)
        else current_opening
    )
    try:
        bootstrap["max_rounds"] = int(bootstrap.get("max_rounds") or 3)
    except (TypeError, ValueError):
        bootstrap["max_rounds"] = 3
    if identity_statement and len(bootstrap["style_instruction"]) < 40:
        bootstrap["style_instruction"] = (
            f"{bootstrap['style_instruction']} Keep the opening grounded in this "
            f"identity: {identity_statement[:160]}"
        )

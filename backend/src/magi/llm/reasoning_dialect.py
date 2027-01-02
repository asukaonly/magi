"""Default vendor dialects and model-specific effort controls for LLM calls.

The endpoint selects the transport. A model's resolved vendor determines
its dialect, including on multi-vendor gateways. Known model families can
constrain the effort further or require controls from their hosting service.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Callable, Dict, Optional

from ..config.models import ModelVendor, ThinkingDepth


class ReasoningDialect(str, Enum):
    """How a vendor expresses LLM reasoning/thinking control."""

    NONE = "none"
    OPENAI_EFFORT = "openai_effort"
    DEEPSEEK_THINKING = "deepseek_thinking"
    ANTHROPIC_BUDGET = "anthropic_budget"
    DASHSCOPE_ENABLE = "dashscope_enable"
    GLM_TOGGLE = "glm_toggle"


# vendor → dialect. Only ``GENERIC`` maps to ``NONE`` (no verified
# reasoning-control payload). Grok and Gemini expose a top-level
# ``reasoning_effort`` on their OpenAI-compatible endpoints; Kimi and
# MiniMax use the ``extra_body.thinking`` toggle. DeepSeek is its own
# vendor because although its transport is OpenAI-compatible, its
# thinking mode also requires ``extra_body.thinking`` toggles.
_VENDOR_TO_DIALECT: Dict[ModelVendor, "ReasoningDialect"] = {
    ModelVendor.OPENAI: ReasoningDialect.OPENAI_EFFORT,
    ModelVendor.DEEPSEEK: ReasoningDialect.DEEPSEEK_THINKING,
    ModelVendor.ANTHROPIC: ReasoningDialect.ANTHROPIC_BUDGET,
    ModelVendor.DASHSCOPE: ReasoningDialect.DASHSCOPE_ENABLE,
    ModelVendor.GLM: ReasoningDialect.GLM_TOGGLE,
    ModelVendor.GROK: ReasoningDialect.OPENAI_EFFORT,
    ModelVendor.GEMINI: ReasoningDialect.OPENAI_EFFORT,
    ModelVendor.KIMI: ReasoningDialect.GLM_TOGGLE,
    ModelVendor.MINIMAX: ReasoningDialect.GLM_TOGGLE,
    ModelVendor.XIAOMIMIMO: ReasoningDialect.GLM_TOGGLE,
    ModelVendor.GENERIC: ReasoningDialect.NONE,
}


def resolve_dialect(vendor: ModelVendor | None) -> ReasoningDialect:
    """Look up the reasoning dialect for ``vendor``.

    Unknown / missing vendors map to ``NONE`` rather than guessing a
    provider — the safer default. Calling code is expected to pass the
    vendor declared on the resolved model meta; if that's missing, the
    caller should leave reasoning alone rather than inject parameters
    blindly.
    """
    if vendor is None:
        return ReasoningDialect.NONE
    return _VENDOR_TO_DIALECT.get(vendor, ReasoningDialect.NONE)


# ---------------------------------------------------------------------------
# Builders
#
# Each builder takes a ThinkingDepth and returns a dict that is merged into
# the LLM call kwargs. Builders return either:
#   {"_kwargs": {...}}     to spread top-level kwargs (Anthropic, OpenAI)
#   {"_extra_body": {...}} to spread into extra_body (DashScope, GLM)
# ---------------------------------------------------------------------------


def _none_builder(_depth: ThinkingDepth) -> Dict[str, Any]:
    return {}


def _openai_effort_builder(depth: ThinkingDepth) -> Dict[str, Any]:
    if depth == ThinkingDepth.NONE:
        return {}

    mapping = {
        ThinkingDepth.LOW: "low",
        ThinkingDepth.MEDIUM: "medium",
        ThinkingDepth.HIGH: "high",
        ThinkingDepth.MAX: "high",
    }
    return {"_kwargs": {"reasoning_effort": mapping.get(depth, "medium")}}


def _deepseek_thinking_builder(depth: ThinkingDepth) -> Dict[str, Any]:
    if depth == ThinkingDepth.NONE:
        return {"_extra_body": {"thinking": {"type": "disabled"}}}

    return {
        "_kwargs": {"reasoning_effort": _three_level_effort(depth)},
        "_extra_body": {"thinking": {"type": "enabled"}},
    }


def _three_level_effort(depth: ThinkingDepth) -> str:
    if depth in {ThinkingDepth.NONE, ThinkingDepth.LOW}:
        return "low"
    return "max" if depth is ThinkingDepth.MAX else "high"


def model_reasoning_effort(
    dialect: ReasoningDialect, model_id: str, provider: str, depth: ThinkingDepth,
) -> str | None:
    """Return the exact effort sent for a known model, or defer to the dialect."""
    model = model_id.lower()
    requested: str = depth.value
    if dialect is ReasoningDialect.GLM_TOGGLE:
        if model.startswith(("glm-5.3", "glm-5.4", "kimi-k3.1")):
            return _three_level_effort(depth)
        if model.startswith(("kimi-k3.2", "minimax-m3.1-flash", "minimax-m4")):
            return "low" if depth is ThinkingDepth.NONE else requested
    if dialect is ReasoningDialect.DEEPSEEK_THINKING:
        if depth is ThinkingDepth.NONE or (provider == "minimax" and model == "deepseek-flash"):
            return requested
        if provider == "dashscope" and model == "deepseek-v4-pro" and depth is ThinkingDepth.LOW:
            return "high"
        return _three_level_effort(depth)
    if dialect is ReasoningDialect.DASHSCOPE_ENABLE:
        if model in {"qwen4-max", "qwen4-35b-a3b"}:
            return {"medium": "high", "max": "xhigh"}.get(requested, requested)
        if model.startswith(("qwen3.8-max", "qwen3.8-flash", "qwen3.6-flash")):
            return "xhigh" if depth in {ThinkingDepth.HIGH, ThinkingDepth.MAX} else requested
    if dialect is ReasoningDialect.OPENAI_EFFORT:
        if model.startswith(("gemini-3.", "gemini-4-")) or model == "gemini-helium":
            if depth is ThinkingDepth.NONE:
                if model in {
                    "gemini-helium", "gemini-3.6-flash", "gemini-3.5-flash",
                    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                }:
                    return "minimal"
                return "low"
            if depth is ThinkingDepth.MAX:
                return "xhigh" if model in {"gemini-4-neon", "gemini-4-hydrogen", "gemini-helium"} else "high"
            return requested
        if model == "grok-4.3":
            return "medium" if depth in {ThinkingDepth.HIGH, ThinkingDepth.MAX} else requested
        if model in {"grok-4.5", "grok-4.6", "grok-4.7"}:
            return {"none": "low", "max": "xhigh"}.get(requested, requested)
    return None


# Anthropic exposes budgeted "extended thinking" via a token budget per
# depth. Single source of truth: both ``_anthropic_budget_builder`` and the
# provider-bridge options path read this map, so tuning a value (which
# affects per-call cost) only needs one edit. ``NONE`` maps to ``None``
# meaning "no thinking".
ANTHROPIC_THINKING_BUDGETS: Dict[ThinkingDepth, Optional[int]] = {
    ThinkingDepth.NONE: None,
    ThinkingDepth.LOW: 2048,
    ThinkingDepth.MEDIUM: 8192,
    ThinkingDepth.HIGH: 16384,
    ThinkingDepth.MAX: 32768,
}


def anthropic_thinking_is_adaptive_only(model_id: str) -> bool:
    """Identify models that reject explicit thinking token budgets."""
    m = model_id.lower()
    if re.search(r"(?:opus|sonnet|haiku|fable)-5(?:-|$)", m):
        return True
    match = re.search(r"opus-4-(\d+)", m)
    return bool(match and int(match.group(1)) >= 7)


def anthropic_thinking_is_required(model_id: str) -> bool:
    """Identify models that cannot turn thinking off."""
    return bool(re.search(r"(?:(?:opus|sonnet)-5-[56]|fable-5)(?:-|$)", model_id.lower()))


def _anthropic_budget_builder(depth: ThinkingDepth) -> Dict[str, Any]:
    tokens = ANTHROPIC_THINKING_BUDGETS.get(depth)
    if tokens is None:
        return {}
    return {"_kwargs": {"thinking": {"type": "enabled", "budget_tokens": tokens}}}


def _dashscope_enable_builder(depth: ThinkingDepth) -> Dict[str, Any]:
    return {"_extra_body": {"enable_thinking": depth != ThinkingDepth.NONE}}


def _glm_toggle_builder(depth: ThinkingDepth) -> Dict[str, Any]:
    if depth == ThinkingDepth.NONE:
        return {"_extra_body": {"thinking": {"type": "disabled"}}}
    return {}


_BUILDERS: Dict[ReasoningDialect, Callable[[ThinkingDepth], Dict[str, Any]]] = {
    ReasoningDialect.NONE: _none_builder,
    ReasoningDialect.OPENAI_EFFORT: _openai_effort_builder,
    ReasoningDialect.DEEPSEEK_THINKING: _deepseek_thinking_builder,
    ReasoningDialect.ANTHROPIC_BUDGET: _anthropic_budget_builder,
    ReasoningDialect.DASHSCOPE_ENABLE: _dashscope_enable_builder,
    ReasoningDialect.GLM_TOGGLE: _glm_toggle_builder,
}


def build_reasoning_payload(
    dialect: ReasoningDialect, depth: ThinkingDepth
) -> Dict[str, Any]:
    """Return the dialect-specific payload fragment.

    The returned dict has at most two keys:
    - ``_kwargs``      → merge into top-level call kwargs
    - ``_extra_body``  → merge into the ``extra_body`` sub-dict
    """
    builder = _BUILDERS.get(dialect, _none_builder)
    return builder(depth)


def merge_payload(kwargs: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    """Apply a dialect payload to an existing call-kwargs dict in place-like fashion."""
    extra_body_patch = payload.get("_extra_body")
    if extra_body_patch:
        existing = kwargs.get("extra_body", {})
        kwargs["extra_body"] = {**existing, **extra_body_patch}
    kwargs_patch = payload.get("_kwargs")
    if kwargs_patch:
        kwargs.update(kwargs_patch)
    return kwargs


__all__ = [
    "ANTHROPIC_THINKING_BUDGETS",
    "ReasoningDialect",
    "anthropic_thinking_is_adaptive_only",
    "build_reasoning_payload",
    "merge_payload",
    "model_reasoning_effort",
    "resolve_dialect",
]

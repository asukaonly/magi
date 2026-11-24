"""Simplify stored persona config JSON to situational_shifts and closeness_growth.

Converts legacy signature_triggers, quiet_hours, persona_layers,
milestone_conditions, and dynamic_state_rules in personas.config_json into the
lean unified schema while preserving user edits and ownership flags.
"""

from __future__ import annotations

import json
from typing import Any

from alembic import op

revision = "v6"
down_revision = "v5"
branch_labels = None
depends_on = None

_LEGACY_KEYS = (
    "signature_triggers",
    "quiet_hours",
    "persona_layers",
    "milestone_conditions",
    "dynamic_state_rules",
)


def _norm_key(text: str) -> str:
    return "".join(str(text or "").split()).casefold()


def _flatten_modifiers(modifiers: Any) -> str:
    if not isinstance(modifiers, dict):
        return ""
    parts: list[str] = []
    shifts = modifiers.get("behavior_shifts")
    if isinstance(shifts, list):
        parts.extend(str(item).strip() for item in shifts if str(item).strip())
    elif isinstance(shifts, str) and shifts.strip():
        parts.append(shifts.strip())
    for key in ("memory_behavior", "protective_bias", "sarcasm_bounds"):
        val = str(modifiers.get(key) or "").strip()
        if val:
            parts.append(val)
    voice_unlocks = modifiers.get("voice_unlocks")
    if isinstance(voice_unlocks, list):
        cleaned = [str(item).strip() for item in voice_unlocks if str(item).strip()]
        if cleaned:
            parts.append("; ".join(cleaned))
    return " ".join(parts).strip()


def _quiet_hour_shift_text(condition: str, clamps: Any) -> str:
    if isinstance(clamps, dict) and clamps:
        summary = ", ".join(f"{k}={v}" for k, v in clamps.items())
        return f"Lower persona intensity and prioritize direct help ({summary})."
    return f"Lower persona intensity and respond directly when: {condition}".strip()


def _convert_config(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    changed = False
    has_legacy = any(key in data for key in _LEGACY_KEYS)

    # 1. situational_shifts
    shifts: list[dict[str, Any]] = []
    seen_when: set[str] = set()
    existing_shifts = data.get("situational_shifts")
    if isinstance(existing_shifts, list):
        for item in existing_shifts:
            if not isinstance(item, dict):
                continue
            when = str(item.get("when") or "").strip()
            shift = str(item.get("shift") or "").strip()
            if not when and not shift:
                continue
            key = _norm_key(when or shift)
            if key in seen_when:
                continue
            seen_when.add(key)
            shifts.append(
                {
                    "when": when,
                    "shift": shift,
                    "serious_clamp": bool(item.get("serious_clamp", False)),
                }
            )

    raw_triggers = data.get("signature_triggers")
    if isinstance(raw_triggers, list):
        for item in raw_triggers:
            if not isinstance(item, dict):
                continue
            trigger_id = str(item.get("trigger_id") or "").strip().lower()
            when = str(item.get("activates_when") or "").strip()
            shift = str(item.get("behavior_shift") or "").strip()
            if not when and not shift:
                continue
            key = _norm_key(when or shift)
            if key in seen_when:
                continue
            seen_when.add(key)
            shifts.append(
                {
                    "when": when,
                    "shift": shift,
                    "serious_clamp": trigger_id == "crisis",
                }
            )
            changed = True

    raw_quiet = data.get("quiet_hours")
    if isinstance(raw_quiet, list):
        for item in raw_quiet:
            if not isinstance(item, dict):
                continue
            condition = str(item.get("condition") or "").strip()
            if not condition:
                continue
            key = _norm_key(condition)
            if key in seen_when:
                continue
            seen_when.add(key)
            shifts.append(
                {
                    "when": condition,
                    "shift": _quiet_hour_shift_text(condition, item.get("clamps")),
                    "serious_clamp": True,
                }
            )
            changed = True

    # 2. closeness_growth
    existing_growth = data.get("closeness_growth")
    familiar = ""
    close = ""
    turning_point = ""
    if isinstance(existing_growth, dict):
        familiar = str(existing_growth.get("familiar") or "").strip()
        close = str(existing_growth.get("close") or "").strip()
        turning_point = str(existing_growth.get("turning_point") or "").strip()

    raw_layers = data.get("persona_layers")
    if isinstance(raw_layers, list):
        non_surface: list[tuple[float, int, str, str]] = []
        for idx, layer in enumerate(raw_layers):
            if not isinstance(layer, dict):
                continue
            layer_id = str(layer.get("layer_id") or "").strip().lower()
            if layer_id == "surface":
                continue
            text = _flatten_modifiers(layer.get("modifiers"))
            if not text:
                continue
            cond = layer.get("unlock_condition") if isinstance(layer.get("unlock_condition"), dict) else {}
            trust = float(cond.get("trust_level_gte") or 0.0)
            has_ms = 0.01 if str(cond.get("milestone_required") or "").strip() else 0.0
            non_surface.append((trust + has_ms, idx, layer_id, text))
        non_surface.sort(key=lambda entry: (entry[0], entry[1]))
        if non_surface:
            if len(non_surface) == 1:
                _, _, lid, text = non_surface[0]
                if lid == "revealed" and not close:
                    close = text
                elif not familiar:
                    familiar = text
            else:
                if not familiar:
                    familiar = non_surface[0][3]
                if not close:
                    close = non_surface[-1][3]
            changed = True

    raw_milestones = data.get("milestone_conditions")
    if isinstance(raw_milestones, dict) and not turning_point:
        for val in raw_milestones.values():
            candidate = str(val or "").strip()
            if candidate:
                turning_point = candidate
                changed = True
                break

    if has_legacy or "situational_shifts" not in data or "closeness_growth" not in data:
        changed = True

    updated = {k: v for k, v in data.items() if k not in _LEGACY_KEYS}
    updated["situational_shifts"] = shifts
    updated["closeness_growth"] = {
        "familiar": familiar,
        "close": close,
        "turning_point": turning_point,
    }
    return updated, changed


def upgrade() -> None:
    db = op.get_bind()
    rows = db.exec_driver_sql("SELECT persona_id, config_json FROM personas").fetchall()
    for persona_id, raw_json in rows:
        if not isinstance(raw_json, str) or not raw_json.strip():
            continue
        try:
            data = json.loads(raw_json)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        updated, changed = _convert_config(data)
        if changed:
            db.exec_driver_sql(
                "UPDATE personas SET config_json = ? WHERE persona_id = ?",
                (json.dumps(updated, ensure_ascii=False), persona_id),
            )


def downgrade() -> None:
    # Schema simplification of stored JSON configs is one-way.
    pass

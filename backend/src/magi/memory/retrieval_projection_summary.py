"""Summary and status helpers for historical recall projection."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.capabilities import RecallStatus


WEATHER_LABELS_ZH = {
    "humid": "潮湿天气",
    "rainy": "雨天",
    "sunny": "晴天",
    "cloudy": "阴天",
    "windy": "刮风天气",
    "stormy": "暴风雨天气",
    "hot": "炎热天气",
    "cold": "寒冷天气",
    "snowy": "下雪天",
}


def build_summary(
    *,
    findings: list[dict[str, Any]],
    status: str,
) -> str:
    if status == "not_found":
        return "未检索到可确认的历史记忆。"

    primary = findings[0] if findings else {}
    if primary.get("kind") == "relationship":
        return _relationship_summary(findings)

    statement = str(primary.get("statement") or "").strip()
    if statement and primary.get("evidence_semantics") == "historical_record":
        author = primary.get("author_type")
        speaker = {"user": "用户", "assistant": "助手"}.get(author) if isinstance(author, str) else None
        if speaker:
            return f"当时{speaker}说：{statement}"
        return f"当时记录：{statement}"
    return statement or "已检索到相关历史记忆。"


def derive_status(findings: list[dict[str, Any]]) -> RecallStatus:
    if not findings:
        return "not_found"
    statuses = {str(item.get("status") or "").strip() for item in findings}
    if "conflicted" in statuses or "contradicted" in statuses:
        return "conflicted"
    return "found"


def _target_label(item: dict[str, Any]) -> str:
    target = str(item["target"])
    kind = item["target_slug_type"]
    if kind == "weather_state":
        return WEATHER_LABELS_ZH.get(target.lower(), target.replace("-", " "))
    return target


_PREFERENCE_TEMPLATES = {
    "LIKES": "你喜欢{}。",
    "DISLIKES": "你讨厌{}。",
    "INTERESTED_IN": "你对{}感兴趣。",
    "FOLLOWS": "你关注{}。",
    "USES": "你有使用{}的记录。",
}


def _relationship_summary(findings: list[dict[str, Any]]) -> str:
    """Apply second-person wording only to relationships bound to the requester."""
    first = findings[0]
    predicate = first["predicate"]
    template = _PREFERENCE_TEMPLATES.get(predicate)
    if not first["subject_is_owner"] or template is None:
        return str(first["statement"])

    labels: list[str] = []
    for item in findings:
        if item["kind"] != "relationship" or not item["subject_is_owner"] or item["predicate"] != predicate:
            break
        label = _target_label(item)
        if label not in labels:
            labels.append(label)
        if len(labels) == 3:
            break
    return template.format("、".join(labels))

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
    query: str,
    status: str,
) -> str:
    if status == "not_found":
        return "未检索到可确认的历史记忆。"

    relationships = [f for f in findings if f.get("kind") == "relationship"]
    if relationships:
        return _relationship_summary(relationships, grouped=is_list_like_query(query))

    assertion_findings = [f for f in findings if f.get("kind") == "assertion"]
    if assertion_findings:
        return str(assertion_findings[0].get("statement") or "").strip() or "已检索到相关历史记忆。"

    reflection_findings = [f for f in findings if f.get("kind") == "reflection"]
    if reflection_findings:
        return str(reflection_findings[0].get("statement") or "").strip() or "已检索到相关历史记忆。"

    primary = findings[0] if findings else {}
    statement = str(primary.get("statement") or "").strip()
    if statement and primary.get("evidence_semantics") == "historical_record":
        author = primary.get("author_type")
        speaker = {"user": "用户", "assistant": "助手"}.get(author) if isinstance(author, str) else None
        if speaker:
            return f"当时{speaker}说：{statement}"
        return f"当时记录：{statement}"
    return statement or f"关于「{query}」的历史记忆。" if findings else "已检索到相关历史记忆。"


def derive_status(findings: list[dict[str, Any]]) -> RecallStatus:
    if not findings:
        return "not_found"
    statuses = {str(item.get("status") or "").strip() for item in findings}
    if "conflicted" in statuses or "contradicted" in statuses:
        return "conflicted"
    return "found"


def is_list_like_query(query: str) -> bool:
    query_lower = str(query or "").strip().lower()
    return any(token in query_lower for token in ("哪些", "什么", "谁", "哪几个", "which", "what"))


def _target_label(item: dict[str, Any]) -> str:
    target = str(item["target"])
    kind = item["target_slug_type"]
    if kind == "weather_state":
        return WEATHER_LABELS_ZH.get(target.lower(), target.replace("-", " "))
    if kind == "topic":
        return f"{target.replace('-', ' ')}题材"
    return target


_PREFERENCE_TEMPLATES = {
    "LIKES": "你喜欢{}。",
    "DISLIKES": "你讨厌{}。",
    "INTERESTED_IN": "你对{}感兴趣。",
    "FOLLOWS": "你关注{}。",
    "USES": "你有使用{}的记录。",
}


def _relationship_summary(relationships: list[dict[str, Any]], *, grouped: bool) -> str:
    """Apply second-person wording only to relationships bound to the requester."""
    first = relationships[0]
    predicate = first["predicate"]
    template = _PREFERENCE_TEMPLATES.get(predicate)
    if not first["subject_is_owner"] or template is None:
        return str(first["statement"])

    labels: list[str] = []
    for item in relationships:
        if not item["subject_is_owner"] or item["predicate"] != predicate:
            break
        label = _target_label(item)
        if label not in labels:
            labels.append(label)
        if not grouped or len(labels) == 3:
            break
    return template.format("、".join(labels))

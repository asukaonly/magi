"""Render standalone retained-record responses in the chat domain."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from magi.agent.execution.initial_read import ReadAnswer
from magi.i18n import t
from magi.memory.fact_delivery import FactDelivery, delivered_fact_guidance, verified_reply_original

_PROTOCOL_TEXT = re.compile(
    r"""</?tool(?:_call|_result)?[\s>]|\bmemory_query\b|["'](?:tool_calls?|function|arguments)["']\s*:""",
    re.I,
)


def _message(key: str, *, excerpt: str = "", count: int = 0) -> str:
    return t(f"chat.lookup.{key}", excerpt=excerpt, count=count)


def _quote(finding: dict[str, Any]) -> str:
    """Quote a whole short statement as inert text, never an executable command."""
    raw = finding.get("statement")
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 480 or _PROTOCOL_TEXT.search(raw):
        return ""
    # Keep markdown, HTML, links and attachment syntax inert in the chat body.
    line = " ".join(raw.split())
    if "://" in line or "<" in line or ">" in line or "`" in line:
        return ""
    date = ""
    timestamp = finding.get("occurred_at")
    if isinstance(timestamp, (int, float)) and 0 < timestamp < 253402214400:
        date = datetime.fromtimestamp(timestamp).date().isoformat() + " "
    return f"{date}`{line}`"


def _present_fact(
    recall: dict[str, Any], guidance: FactDelivery,
) -> ReadAnswer:
    """Use only the bound originals for an explicit lookup with no generation turn."""
    limits = {*guidance.missing, *(fact["limitation"] for fact in guidance.facts)}
    if guidance.strategy == "abstain":
        return ReadAnswer(_message("unconfirmed"))
    if guidance.strategy == "clarify" or "conflicting_records" in limits:
        return ReadAnswer(_message("ambiguous" if "conflicting_records" in limits else "clarify_identity"))

    records = {
        item.get("memory_ref"): item for item in recall["findings"]
        if isinstance(item, dict) and isinstance(item.get("memory_ref"), str)
    }
    refs = list(dict.fromkeys(
        fact["memory_ref"] for fact in guidance.facts
        if fact["support"] == "direct" and not fact["limitation"]
    ))
    if not refs and guidance.strategy == "qualify":
        refs = list(dict.fromkeys(fact["memory_ref"] for fact in guidance.facts))
    if not refs:
        return ReadAnswer(_message("unconfirmed"))

    # The quoted record must also be the one the user can reopen or correct.
    bound = [records[ref] for ref in refs]
    cited = {
        "findings": bound,
        "asset_refs": [item for item in recall.get("asset_refs") or [] if item.get("event_id") in refs],
    }
    excerpt = _quote(bound[0])
    answer = _message("found", excerpt=excerpt) if excerpt else _message("inspect")
    if guidance.strategy == "qualify":
        constraint = next((key for key in (
            "identity_uncertain", "outcome_unconfirmed", "historical_only",
        ) if key in limits), "detail_missing")
        answer += " " + _message(constraint)
    return ReadAnswer(answer, cited)


def render_record_answer(query: str, recall: dict[str, Any]) -> ReadAnswer:
    """Bind the visible quote and the clickable reference to the same original."""
    if not query:
        return ReadAnswer(_message("clarify"))
    coverage = recall.get("coverage")
    coverage = coverage if isinstance(coverage, dict) else {}
    limit = recall.get("fact_limit")
    archive = coverage.get("archive_coverage")
    incomplete = isinstance(archive, dict) and archive.get("status") in {"partial", "failed", "stale", "skipped"}
    if recall.get("status") in {"conflicted", "ambiguous"}:
        return ReadAnswer(_message("ambiguous"))
    findings = recall.get("findings")
    if not isinstance(findings, list):
        return ReadAnswer(_message("failed"))
    guidance = delivered_fact_guidance(recall, findings)
    enough = (
        recall.get("status") == "found"
        and recall.get("answerability") == "sufficient"
        and recall.get("insufficient_evidence") is False
        and not limit
    )
    hints = recall.get("answering_hints")
    if isinstance(hints, dict) and hints.get("dialogue_target") == "reply":
        # A matching user message alone never answers "what did you say?".
        reply = verified_reply_original(findings) if enough and guidance is None else None
        if reply is None:
            return ReadAnswer(_message("incomplete" if incomplete else "unconfirmed"))
        excerpt = _quote(reply)
        answer = _message("prior_reply", excerpt=excerpt) if excerpt else _message("inspect")
        return ReadAnswer(f"{answer}\n\n{_message('incomplete')}" if incomplete else answer, {"findings": [reply]})
    if guidance is not None:
        fact = _present_fact(recall, guidance)
        answer = fact.text
        return ReadAnswer(f"{answer}\n\n{_message('incomplete')}" if incomplete else answer, fact.citations)
    if limit in {"unconfirmed_fact_subject", "unconfirmed_fact_attribute"}:
        return ReadAnswer(_message("incomplete" if incomplete else "missing"))
    total = coverage.get("total_count")
    if (
        enough and not incomplete and coverage.get("can_claim_total") is True
        and isinstance(total, int) and not isinstance(total, bool) and total >= 0
    ):
        return ReadAnswer(_message("count", count=total), recall)
    if not findings:
        return ReadAnswer(_message("incomplete" if incomplete else "missing"))
    # Reuse the existing clickable, reauthorizable citation projection. Do not
    # promote partial candidates or unresolved subject matches into answer text.
    if not enough:
        return ReadAnswer(_message("incomplete" if incomplete else "partial"), recall)
    first = findings[0]
    excerpt = _quote(first) if isinstance(first, dict) else ""
    answer = _message("found", excerpt=excerpt) if excerpt else _message("inspect")
    return ReadAnswer(f"{answer}\n\n{_message('incomplete')}" if incomplete else answer, recall)

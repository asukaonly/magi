"""Traceable source references and conservative filtering of retained evidence."""
from __future__ import annotations

import json
from typing import Any

from ...memory.hybrid_retrieval.models import RetrievalPayload
from ...memory.hybrid_retrieval.recorded_value import observation_timestamp, recorded_value
from ...memory.source_read_governance import EvidenceRead
from ..source_store import source_object_identity


def event_metadata(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("metadata") or event.get("metadata_json") or {}
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def event_source_ref(event: dict[str, Any]) -> dict[str, Any] | None:
    metadata = event_metadata(event)
    keys = ("source_connection_id", "source_id", "source_object_id", "source_object_version")
    if not all(isinstance(metadata.get(key), str) and metadata[key] for key in keys):
        return None
    return {
        "connection_id": metadata[keys[0]], "source_id": metadata[keys[1]],
        "object_id": metadata[keys[2]], "version": metadata[keys[3]],
        "identity": source_object_identity(metadata[keys[0]], metadata[keys[1]], metadata[keys[2]]),
        "event_id": event.get("event_id"), "source_type": event.get("source"),
        "thread_id": metadata.get("thread_id"),
    }


def annotate_local_findings(recall: dict[str, Any], payload: RetrievalPayload) -> None:
    refs = {str(event.get("event_id")): event_source_ref(event) for event in payload.l1_events}
    for finding in recall["findings"]:
        finding["origin"] = "memory"
        feedback = str(finding.get("feedback_ref") or "")
        event_id = feedback.removeprefix("event:") if feedback.startswith("event:") else None
        if event_id and refs.get(str(event_id)):
            finding["source_ref"] = refs[str(event_id)]


def retained_reads(findings: list[dict[str, Any]]) -> list[EvidenceRead]:
    """Preserve version, time and historical scope for every retained dependency."""
    reads: list[EvidenceRead] = []
    for finding in findings:
        for record in (finding, *finding.get("conversation_context", [])):
            ref = record.get("source_ref")
            if ref:
                reads.append(EvidenceRead(
                    source_type=str(ref.get("source_type") or ""), source_item_id=ref["identity"],
                    source_version=ref["version"], occurred_at=record.get("occurred_at"),
                    event_ids=(ref["event_id"],) if ref.get("event_id") else (),
                    historical=record.get("evidence_semantics") == "historical_record",
                ))
            elif record.get("memory_ref"):
                reads.append(EvidenceRead(
                    source_type=str(record.get("source") or ""), source_item_id="",
                    occurred_at=record.get("occurred_at"), event_ids=(record["memory_ref"],),
                    historical=record.get("evidence_semantics") == "historical_record",
                ))
    return reads


def merge_findings(retained: list[dict[str, Any]], live: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One source revision contributes once; live state preserves prior-version context."""
    observed = {item["source_ref"]["identity"]: item for item in live}
    result = []
    for item in retained:
        ref = item.get("source_ref") or {}
        current = observed.get(ref.get("identity"))
        if current is None:
            result.append(item)
        elif ref.get("version") != current["source_ref"]["version"]:
            current.setdefault("prior_versions", []).append(ref)
    return [*live, *result]


def rank_latest_observations(
    ranked: list[dict[str, Any]], payload: RetrievalPayload, query: str,
) -> bool:
    """Order comparable, visible observations by their occurrence time."""
    grounding = payload.trace.get("grounding_filter") or {}
    value = recorded_value(query)
    if grounding.get("kept_relationships") or not (grounding.get("applied") or value):
        return False
    events = {event["event_id"]: event for event in payload.l1_events if event.get("event_id")}
    places: set[str] = set()
    dated: list[tuple[float, dict[str, Any]]] = []
    remaining = []
    undated = False
    for item in ranked:
        if item.get("origin") != "memory" or item.get("kind") != "event" or item.get("memory_ref") not in events:
            remaining.append(item)
            continue
        if value:
            reading = value.reading(str(item.get("statement") or ""))
            if not reading:
                remaining.append(item)
                continue
            places.add(reading[0])
        timestamp = observation_timestamp(events[item["memory_ref"]])
        if timestamp is None:
            remaining.append(item)
            undated = True
        else:
            dated.append((timestamp, item))
    if not dated:
        return False
    dated.sort(key=lambda pair: pair[0], reverse=True)
    ranked[:] = [item for _, item in dated] + remaining
    anchor = payload.trace.get("observation_anchor_event_id")
    if payload.trace.get("observation_ambiguous") or (anchor and anchor != ranked[0].get("memory_ref")):
        return False
    return not undated and len(places) <= 1 and (len(dated) == 1 or dated[0][0] > dated[1][0])


def structured_reads(events: list[dict[str, Any]]) -> list[EvidenceRead]:
    """Check the complete set behind a structured result, including undisplayed rows."""
    return retained_reads([
        {
            "source": row["source"], "memory_ref": row["event_id"], "occurred_at": row["timestamp"],
            "source_ref": event_source_ref(row),
        }
        for row in events
    ])


def limit_structured_claims(recall: dict[str, Any]) -> None:
    """If source coverage is uncertain, individual observations remain usable."""
    for result in recall.get("structured_results", []):
        coverage = result.setdefault("coverage", {})
        coverage.update(
            kind="partial", can_claim_total=False, total_count=None, omitted_count=None,
            reason=coverage.get("reason") or "source_coverage_incomplete",
        )
        summary = result.get("summary") or {}
        result["summary"] = {key: summary[key] for key in ("metric_label", "scope_label") if key in summary}

def retrieval_access(
    recall: dict[str, Any], *, native_only: bool, policy: str, reports: list[dict[str, Any]],
) -> dict[str, Any]:
    """Keep authority, checked sources and page hits distinct. Never infer a read from eligibility."""
    permitted = "native_chat" if native_only else "private_records"
    incomplete = recall["coverage"].get("reason") == "local_retrieval_timeout"
    checked = [] if incomplete else ["native_chat" if native_only else "retained_search"]
    for origin, label in (("accepted_sync", "sync_coverage"), ("source", "live")):
        if any(report.get("origin") == origin for report in reports):
            checked.append(label)
    findings = recall.get("findings") or []
    live = sum(item.get("origin") == "source" for item in findings)
    return {
        "permitted": permitted, "policy": policy, "checked": checked,
        "matched": {"retained": len(findings) - live, "live": live},
    }

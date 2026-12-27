"""Check provenance before building a behavioral profile from public material."""

from __future__ import annotations

import math
import re
from typing import Any, get_args
from urllib.parse import parse_qsl, urlencode, urlsplit

from .anchors import subject_in_text
from .identity import build_reference_fingerprint, normalize
from .models import (
    ReferenceCitation,
    ReferenceDossier,
    ReferenceEvidenceItem,
    ReferenceIdentity,
    ReferenceResearchLevel,
    ReferenceSource,
    ReferenceSourceType,
)

PROFILE_DIMENSIONS = (
    "ordinary_baseline",
    "judgment_patterns",
    "speech_rhythm",
    "interaction_patterns",
    "signature_markers",
    "contrast_contexts",
    "version_notes",
)
_PRIMARY = {"official", "first_party"}
_TRUSTED = {*_PRIMARY, "reputable_secondary"}
_MIN_SCORE = 0.7


def items(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def strings(value: Any, *, limit: int, length: int = 500) -> list[str]:
    return [v.strip()[:length] for v in items(value) if isinstance(v, str) and v.strip()][:limit]


def score(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if 0 <= value <= 1 and math.isfinite(value) else 0.0


def site(url: str) -> str:
    """Group sibling hosts conservatively, including common country-code suffixes."""
    host = (urlsplit(url).hostname or "").casefold().rstrip(".")
    parts = host.split(".")
    country = (
        len(parts[-1]) == 2
        and len(parts) >= 3
        and parts[-2]
        in {
            "ac",
            "co",
            "com",
            "edu",
            "gov",
            "net",
            "org",
        }
    )
    return ".".join(parts[-3:] if country else parts[-2:])


def document_key(url: str) -> tuple[str, str, str]:
    parsed = urlsplit(url)
    params = sorted(
        (k, v)
        for k, v in parse_qsl(parsed.query)
        if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid", "ref"}
    )
    return (
        (parsed.hostname or "").casefold().removeprefix("www."),
        parsed.path.rstrip("/"),
        urlencode(params),
    )


def _strong(source: ReferenceSource) -> bool:
    try:
        endpoint = urlsplit(source.final_url or source.url)
    except ValueError:
        return False
    return (
        source.fetch_status == "fetched"
        and endpoint.scheme in {"http", "https"}
        and bool(endpoint.hostname)
        and source.source_type in _TRUSTED
        and min(source.authority, source.directness) >= _MIN_SCORE
    )


def assess_sources(payload: dict[str, Any], sources: list[ReferenceSource]) -> dict[str, str]:
    """Only an explicit assessment can promote a page beyond unclassified material."""
    by_id = {s.source_id: s for s in sources if s.fetch_status == "fetched"}
    scopes: dict[str, str] = {}
    for raw in items(payload.get("source_assessments")):
        if not isinstance(raw, dict):
            continue
        source = by_id.pop(str(raw.get("source_id")), None)
        if source is None:
            continue
        source_type = raw.get("source_type", "")
        if source_type not in get_args(ReferenceSourceType):
            continue
        source.source_type = source_type
        source.authority = score(raw.get("authority"))
        source.directness = score(raw.get("directness"))
        source.warnings = (source.warnings + strings(raw.get("warnings"), limit=8, length=300))[:8]
        if raw.get("usable", True) is not True:
            source.directness = 0.0
            source.warnings = [
                "This document could not establish the selected subject.",
                *source.warnings,
            ][:8]
        scopes[source.source_id] = str(raw.get("scope"))
    return scopes


def _matches_excerpt(excerpt: str, body: str) -> bool:
    return sum(ch.isalnum() for ch in excerpt) >= 8 and normalize(excerpt) in normalize(body)


def _citations(
    raw: dict[str, Any],
    bodies: dict[str, str],
    source_ids: list[str],
) -> list[ReferenceCitation]:
    passages: dict[tuple[str, str], ReferenceCitation] = {}
    for entry in items(raw.get("citations")):
        if not isinstance(entry, dict):
            continue
        source_id = entry.get("source_id")
        excerpt = entry.get("excerpt")
        if source_id not in source_ids or not isinstance(excerpt, str):
            continue
        excerpt = excerpt.strip()
        if len(excerpt) <= 300 and _matches_excerpt(excerpt, bodies.get(source_id, "")):
            passages[source_id, excerpt] = ReferenceCitation(source_id=source_id, excerpt=excerpt)
    return list(passages.values())[:8]


def _anchored(
    identity: ReferenceIdentity,
    source: ReferenceSource,
    citations: list[ReferenceCitation],
) -> bool:
    passages = [c.excerpt for c in citations if c.source_id == source.source_id]
    return subject_in_text(identity, " ".join([source.title, *passages]), require_scope=True)


def _include_subject_context(
    identity: ReferenceIdentity,
    title: str,
    body: str,
    citation: ReferenceCitation,
) -> None:
    """Retain a nearby named antecedent for a unique passage in the same section."""
    excerpt = citation.excerpt
    if subject_in_text(identity, f"{title} {excerpt}", require_scope=True):
        return
    start = body.find(excerpt)
    if start <= 0 or body.find(excerpt, start + 1) >= 0:
        return
    prefix = body[max(0, start - 160) : start]
    # Never borrow a heading from a previous character's section.
    section = re.split(r"(?m)^[ \t]*#{1,6}[ \t]+", prefix)[-1]
    extended = (section + excerpt).strip()
    if len(extended) <= 300 and subject_in_text(
        identity, f"{title} {extended}", require_scope=True
    ):
        citation.excerpt = extended


def identity_supported(
    payload: dict[str, Any],
    identity: ReferenceIdentity,
    sources: list[ReferenceSource],
    documents: list[dict[str, Any]],
) -> bool:
    """A verdict or a ranked result alone cannot establish identity."""
    bodies = {doc["source_id"]: doc["content"] for doc in documents}
    by_id = {s.source_id: s for s in sources}
    ids = strings(payload.get("supporting_source_ids"), limit=8, length=80)
    citations = _citations(payload, bodies, ids)
    for citation in citations:
        source = by_id[citation.source_id]
        if _strong(source) and _anchored(identity, source, citations):
            source.summary = "\n".join(
                c.excerpt for c in citations if c.source_id == source.source_id
            )[:1200]
            return True
    return False


def extract_evidence(
    payload: dict[str, Any],
    sources: list[ReferenceSource],
    documents: list[dict[str, Any]],
    identity: ReferenceIdentity,
) -> list[ReferenceEvidenceItem]:
    """Keep exact excerpts, downgrading incomplete citations and single-event material."""
    scopes = assess_sources(payload, sources)
    bodies = {doc["source_id"]: doc["content"] for doc in documents}
    by_id = {s.source_id: s for s in sources}
    excerpts: dict[str, list[str]] = {}
    evidence: list[ReferenceEvidenceItem] = []
    for raw in items(payload.get("evidence")):
        if not isinstance(raw, dict):
            continue
        dimension = raw.get("dimension")
        claim = raw.get("claim")
        if (
            dimension not in ("identity", *PROFILE_DIMENSIONS)
            or not isinstance(claim, str)
            or not claim.strip()
        ):
            continue
        ids = strings(raw.get("source_ids"), limit=8, length=80)
        citations = _citations(raw, bodies, ids)
        if not citations:
            continue
        if dimension != "identity" and raw.get("scope") == "pattern":
            for citation in citations:
                key = citation.source_id
                if scopes.get(key) == "pattern":
                    _include_subject_context(identity, by_id[key].title, bodies[key], citation)
        cited = list(dict.fromkeys(c.source_id for c in citations))
        confidence = score(raw.get("confidence"))
        item = ReferenceEvidenceItem(
            dimension=dimension,
            claim=claim.strip()[:1000],
            source_ids=cited,
            confidence=confidence,
            citations=citations,
        )
        is_identity = dimension == "identity"
        event = raw.get("scope") == "event" or any(scopes.get(key) == "event" for key in cited)
        if event and not is_identity:
            item.support = "event"
        elif (
            (
                is_identity
                or (
                    raw.get("scope") == "pattern" and all(scopes.get(k) == "pattern" for k in cited)
                )
            )
            and confidence >= _MIN_SCORE
            and set(cited) == set(ids)
            and all(_strong(by_id[key]) for key in cited)
            and all(_anchored(identity, by_id[key], citations) for key in cited)
        ):
            item.support = "verified"
            for c in citations:
                quotes = excerpts.setdefault(c.source_id, [])
                if c.excerpt not in quotes:
                    quotes.append(c.excerpt)
        evidence.append(item)
        if len(evidence) == 48:
            break
    # Persist bounded supporting passages rather than raw pages or search snippets.
    for key, quotes in excerpts.items():
        by_id[key].summary = "\n".join(quotes)[:1200]
    for item in evidence:
        if item.support == "verified" and not _verified_item(item, identity, by_id):
            item.support = "limited"
    return evidence


def _verified_item(
    item: ReferenceEvidenceItem,
    identity: ReferenceIdentity,
    by_id: dict[str, ReferenceSource],
) -> bool:
    if item.support != "verified" or item.confidence < _MIN_SCORE or not item.citations:
        return False
    if set(item.source_ids) != {c.source_id for c in item.citations}:
        return False
    for citation in item.citations:
        source = by_id.get(citation.source_id)
        if (
            source is None
            or not _strong(source)
            or not _matches_excerpt(citation.excerpt, source.summary)
        ):
            return False
        if not _anchored(identity, source, item.citations):
            return False
    return True


def verified_evidence(dossier: ReferenceDossier) -> list[ReferenceEvidenceItem]:
    """Recheck the proof at consumption time. Do not trust a cached coverage scalar."""
    identity = dossier.canonical_identity
    if (
        not identity
        or dossier.identity_status != "verified"
        or dossier.identity_mismatch
        or dossier.grounding_status not in ("verified", "insufficient")
        or dossier.contradictions
        or dossier.reference_fingerprint != build_reference_fingerprint(identity)
    ):
        return []
    by_id = {source.source_id: source for source in dossier.sources}
    if len(by_id) != len(dossier.sources):
        return []
    valid: list[ReferenceEvidenceItem] = []
    passages: set[str] = set()
    for item in dossier.evidence:
        if not _verified_item(item, identity, by_id):
            continue
        if item.dimension != "identity":
            excerpts = {normalize(c.excerpt) for c in item.citations}
            if not excerpts.difference(passages):
                continue
            passages.update(excerpts)
        valid.append(item)
    return valid if any(item.dimension == "identity" for item in valid) else []


def dossier_is_sufficient(dossier: ReferenceDossier, *, level: ReferenceResearchLevel) -> bool:
    """Require breadth across actual cited documents, not the fetched candidate list."""
    evidence = verified_evidence(dossier)
    if not evidence or level == "none":
        return False
    if level == "identity":
        return True
    if level == "full" and dossier.research_level != "full":
        return False
    if dossier.research_level not in ("full", "representative"):
        return False
    min_dimensions, min_docs = (6, 3) if level == "full" else (4, 2)
    behavioral = [item for item in evidence if item.dimension != "identity"]
    if len({item.dimension for item in behavioral}) < min_dimensions:
        return False
    sources = {source.source_id: source for source in dossier.sources}
    documents: set[tuple[str, str, str]] = set()
    unique_excerpts: set[str] = set()
    sites: set[str] = set()
    primary = 0
    for item in behavioral:
        for citation in item.citations:
            source = sources[citation.source_id]
            url = source.final_url or source.url
            doc = document_key(url)
            excerpt = normalize(citation.excerpt)
            if doc in documents or excerpt in unique_excerpts or not site(url):
                continue
            documents.add(doc)
            unique_excerpts.add(excerpt)
            sites.add(site(url))
            primary += int(source.source_type in _PRIMARY)
    return len(documents) >= min_docs and (len(sites) >= 2 or primary >= min_docs)

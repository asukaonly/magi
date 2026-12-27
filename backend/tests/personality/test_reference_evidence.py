"""Evidence breadth is determined from credible, traceable claims, not URL counts."""

from __future__ import annotations

from typing import Any

import pytest

from magi.personality.reference_research import service
from magi.personality.reference_research.models import ReferenceDossier, ReferenceIdentity

_SUBJECT = ReferenceIdentity(source_kind="fictional_reference", name="Painter")
_DIMENSIONS = service._PROFILE_DIMENSIONS
_IDENTITY = "Painter is a fictional character."
_QUOTES = {
    "ordinary_baseline": "Usually starts a canvas at dawn.",
    "judgment_patterns": "Insists on permission before sharing a portrait.",
    "speech_rhythm": "Speaks in short, measured phrases.",
    "interaction_patterns": "Frequently invites a friend to paint alongside.",
    "signature_markers": "Often plays the same tune when starting a sketch.",
    "contrast_contexts": "Works silently around strangers but hums among friends.",
    "version_notes": "The earlier edition describes a much more talkative painter.",
}


def _claim(dimension: str, index: int, text: str) -> dict[str, Any]:
    source_id = f"source-{index}"
    return {
        "dimension": dimension,
        "claim": text,
        "scope": "identity" if dimension == "identity" else "pattern",
        "confidence": 0.9,
        "source_ids": [source_id],
        "citations": [{"source_id": source_id, "excerpt": text}],
    }


def _material() -> dict[str, Any]:
    return {
        "identity_status": "verified",
        "canonical_identity": _SUBJECT.model_dump(),
        "volatility": "stable",
        "source_assessments": [
            {
                "source_id": f"source-{index}",
                "source_type": "reputable_secondary",
                "authority": 0.9,
                "directness": 0.9,
                "scope": "pattern",
                "usable": True,
                "warnings": [],
            }
            for index in range(1, 4)
        ],
        "evidence": [
            _claim("identity", 1, _IDENTITY),
            *[_claim(key, i % 3 + 1, text) for i, (key, text) in enumerate(_QUOTES.items())],
        ],
    }


class _Web:
    def __init__(self, same_site: bool = False) -> None:
        self.same_site = same_site
        self.read_count = 0

    async def search(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
        return [
            {"url": f"https://s{n}.books{1 if self.same_site else n}.co.uk/{n}"} for n in (1, 2, 3)
        ]

    async def fetch(self, url: str, *, max_chars: int = 12000) -> dict[str, Any]:
        self.read_count += 1
        return {
            "title": "Painter: canonical profile",
            "content": " ".join([_IDENTITY, *_QUOTES.values(), f"Page {url}"]),
        }


async def _research(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
    *,
    web: _Web | None = None,
    force_refresh: bool = True,
    identity: ReferenceIdentity = _SUBJECT,
) -> ReferenceDossier:
    async def llm(**kwargs: Any) -> dict[str, Any]:
        return payload

    monkeypatch.setattr(service, "_run_json_llm", llm)
    web = web or _Web()
    return await service.research_reference(
        identity,
        research_level="full",
        target_language="English",
        search_port=web,
        fetch_port=web,
        force_refresh=force_refresh,
    )


@pytest.fixture(autouse=True)
def _isolate_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "_DOSSIER_CACHE", {})


@pytest.mark.asyncio
async def test_verified_dossier_requires_matching_passages_even_after_cache_or_serialization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = await _research(monkeypatch, _material())
    assert result.sufficient and result.grounding_status == "verified" and result.coverage == 1.0
    assert result.profile_dimensions["ordinary_baseline"] == [_QUOTES["ordinary_baseline"]]
    restored = ReferenceDossier.model_validate_json(result.model_dump_json())
    assert service.dossier_is_sufficient(restored, level="full")
    restored.sources[2].summary = "A completely unrelated page"
    assert not service.dossier_is_sufficient(restored, level="full")
    assert service.dossier_is_sufficient(restored, level="representative")
    restored.evidence[0].citations[0].source_id = "bogus"
    assert not service.verified_evidence(restored)


@pytest.mark.asyncio
@pytest.mark.parametrize("same_site", [False, True])
async def test_cited_distinct_primary_documents_can_share_a_publisher(
    monkeypatch: pytest.MonkeyPatch,
    same_site: bool,
) -> None:
    payload = _material()
    web = _Web(same_site)
    result = await _research(monkeypatch, payload, web=web)
    assert result.sufficient is not same_site
    for assessment in payload["source_assessments"]:
        assessment["source_type"] = "official"
    result = await _research(monkeypatch, payload, web=web)
    assert result.sufficient


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "uncited",
        "low_scores",
        "event_only",
        "event_claims",
        "insufficient_identity",
        "unverified",
        "warnings",
        "community",
        "conflict",
        "missing_passages",
        "low_confidence",
        "unknown_scope",
    ],
)
async def test_faithful_refuses_superficial_breadth(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    payload = _material()
    if reason == "insufficient_identity":
        payload["evidence"].pop(0)
    elif reason == "unverified":
        payload["identity_status"] = "unverified"
    elif reason == "conflict":
        payload["contradictions"] = ["The supplied accounts disagree on the identity."]
    for source in payload["source_assessments"]:
        if reason == "low_scores":
            source["directness"] = 0.05
        elif reason == "event_only":
            source["scope"] = "event"
        elif reason == "community":
            source["source_type"] = "community"
        elif reason == "warnings":
            source["usable"] = False
        elif reason == "unknown_scope":
            source.pop("scope")
    for claim in payload["evidence"]:
        if reason == "missing_passages":
            claim["citations"] = []
        elif reason == "uncited":
            claim["source_ids"] = ["source-1"]
            claim["citations"][0]["source_id"] = "source-1"
        elif reason == "low_confidence":
            claim["confidence"] = 0
        elif reason == "event_claims":
            claim["scope"] = "event"
    result = await _research(monkeypatch, payload)
    assert result.grounding_status == "insufficient" and not result.sufficient
    assert result.warning and not service.dossier_is_sufficient(result, level="full")
    if reason == "uncited":
        assert len(result.sources) == 3 and result.coverage == 1.0
    else:
        assert result.coverage == 0
    if reason.startswith("event"):
        assert result.identity_status == "verified"
        assert all(item.support == "event" for item in result.evidence[1:])
    if reason == "conflict":
        assert result.contradictions and not service.verified_evidence(result)


@pytest.mark.asyncio
async def test_invalid_page_cannot_back_an_otherwise_credible_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _material()
    claim = payload["evidence"][1]
    claim["source_ids"].append("no-source")
    claim["citations"].append({"source_id": "no-source", "excerpt": claim["claim"]})
    result = await _research(monkeypatch, payload)
    limited = result.evidence[1]
    assert limited.support == "limited" and limited.source_ids == ["source-1"]
    assert not result.profile_dimensions["ordinary_baseline"]


@pytest.mark.asyncio
async def test_cache_does_not_reuse_failed_stale_or_public_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    web = _Web()
    material = _material()
    await _research(monkeypatch, material, web=web)
    await _research(monkeypatch, material, web=web, force_refresh=False)
    assert web.read_count == 3
    material["volatility"] = "current"
    await _research(monkeypatch, material, web=web)
    await _research(monkeypatch, material, web=web, force_refresh=False)
    assert web.read_count == 9
    material["volatility"] = "stable"
    material["identity_status"] = "unverified"
    await _research(monkeypatch, material, web=web)
    await _research(monkeypatch, material, web=web, force_refresh=False)
    assert web.read_count == 15
    identity = _SUBJECT.model_copy(update={"source_kind": "public_person_reference"})
    material = _material()
    material["canonical_identity"] = identity.model_dump()
    await _research(monkeypatch, material, web=web, identity=identity)
    await _research(monkeypatch, material, web=web, identity=identity, force_refresh=False)
    assert web.read_count == 21


@pytest.mark.asyncio
async def test_repeating_one_passage_does_not_create_seven_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    material = _material()
    for claim in material["evidence"][1:]:
        claim["citations"][0]["excerpt"] = _QUOTES["ordinary_baseline"]
    result = await _research(monkeypatch, material)
    assert result.coverage == pytest.approx(1 / 7)
    assert not result.sufficient and result.evidence[-1].support == "limited"


@pytest.mark.asyncio
async def test_character_section_anchor_stays_with_the_cited_passage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class CharacterPages(_Web):
        async def fetch(self, url: str, *, max_chars: int = 12000) -> dict[str, Any]:
            return {
                "title": "Artists in this edition",
                "content": (
                    f"Page {url}\n### Painter\n{_IDENTITY} {_QUOTES['ordinary_baseline']}\n"
                    f"### Sculptor\n{_QUOTES['judgment_patterns']}"
                ),
            }

    result = await _research(monkeypatch, _material(), web=CharacterPages())
    assert result.identity_status == "verified"
    assert result.evidence[1].support == "verified"
    assert "Painter" in result.evidence[1].citations[0].excerpt
    assert result.evidence[2].support == "limited"
    assert result.profile_dimensions["judgment_patterns"] == []

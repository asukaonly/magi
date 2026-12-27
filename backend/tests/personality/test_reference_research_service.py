from __future__ import annotations

from typing import Any

import pytest

from magi.personality.reference_research.models import ReferenceIdentity, ReferenceSource
from magi.personality.reference_research.ports import ReferenceFetchError
from magi.personality.reference_research import retrieval, service


def _assessment(index: int) -> dict[str, Any]:
    return {
        "source_id": f"source-{index}",
        "source_type": "reputable_secondary",
        "authority": 0.85,
        "directness": 0.8,
        "scope": "pattern",
    }


def _claim(index: int, dimension: str, excerpt: str) -> dict[str, Any]:
    source_id = f"source-{index}"
    return {
        "dimension": dimension,
        "claim": f"Supported {dimension} claim.",
        "source_ids": [source_id],
        "citations": [{"source_id": source_id, "excerpt": excerpt}],
        "scope": "identity" if dimension == "identity" else "pattern",
        "confidence": 0.8,
    }


class _SearchPort:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
        self.queries.append(query)
        return [
            {
                "title": "Reference official interview",
                "url": "https://example.com/interview",
                "snippet": "A first-person interview about ordinary decisions.",
            },
            {
                "title": "Reference profile",
                "url": "https://example.org/profile",
                "snippet": "A background profile.",
            },
            {
                "title": "Reference dialogue archive",
                "url": "https://archive.example.net/dialogue",
                "snippet": "Dialogue and scene context.",
            },
        ][:limit]


class _FetchPort:
    def __init__(self, *, empty: bool = False) -> None:
        self.urls: list[str] = []
        self.empty = empty

    async def fetch(self, url: str, *, max_chars: int = 12000) -> dict[str, Any]:
        self.urls.append(url)
        return (
            {}
            if self.empty
            else {
                "title": "Reference interview",
                "content": (
                    f"Reference is an author. Keeps ordinary exchanges understated. Evidence from {url}. "
                    + " ".join(
                        f"Details on {dimension}." for dimension in service._PROFILE_DIMENSIONS
                    )
                ),
            }
        )


class _SameDomainSearchPort:
    async def search(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
        _ = query
        return [
            {
                "title": f"Reference source {index}",
                "url": f"https://example.com/source-{index}",
                "snippet": "Behavioral evidence.",
            }
            for index in range(1, 5)
        ][:limit]


class _FakeIpBlockedFetchPort:
    async def fetch(self, url: str, *, max_chars: int = 12000) -> dict[str, Any]:
        _ = (url, max_chars)
        raise ReferenceFetchError(
            "TUN fake-IP compatibility is required",
            code="FAKE_IP_COMPATIBILITY_REQUIRED",
        )


@pytest.mark.asyncio
async def test_identity_verification_returns_reviewable_ambiguity(monkeypatch) -> None:
    responses = [
        {
            "status": "ambiguous",
            "confidence": 0.61,
            "canonical_identity": {
                "source_kind": "fictional_reference",
                "name": "孙悟空",
                "work_title": "西游记",
            },
            "alternatives": [
                {
                    "source_kind": "fictional_reference",
                    "name": "孙悟空",
                    "work_title": "龙珠",
                }
            ],
            "supporting_source_ids": ["source-1"],
        }
    ]

    async def fake_llm(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return responses.pop(0)

    monkeypatch.setattr(service, "_run_json_llm", fake_llm)
    search = _SearchPort()
    fetch = _FetchPort()
    result = await service.verify_reference_identity(
        ReferenceIdentity(
            source_kind="fictional_reference",
            name="孙悟空",
        ),
        target_language="Chinese",
        search_port=search,
        fetch_port=fetch,
    )

    assert result.status == "ambiguous"
    assert result.requires_confirmation is True
    assert result.canonical_identity is not None
    assert result.canonical_identity.work_title == "西游记"
    assert result.alternatives[0].work_title == "龙珠"
    assert len(result.sources) >= 1
    assert search.queries
    assert fetch.urls


@pytest.mark.asyncio
async def test_research_dossier_drops_claims_without_valid_sources(monkeypatch) -> None:
    responses = [
        {"queries": ["Reference ordinary behavior", "Reference transcript"]},
        {
            "canonical_identity": {
                "source_kind": "public_person_reference",
                "name": "Reference",
            },
            "identity_status": "verified",
            "volatility": "evolving",
            "source_assessments": [_assessment(1)],
            "evidence": [
                _claim(1, "identity", "Reference is an author."),
                {
                    **_claim(1, "ordinary_baseline", "Keeps ordinary exchanges understated."),
                    "claim": "Keeps ordinary exchanges understated.",
                },
                _claim(1, "signature_markers", "Invented unsupported catchphrase."),
                {
                    "dimension": "signature_markers",
                    "claim": "Invented unsupported catchphrase.",
                    "source_ids": ["missing-source"],
                    "confidence": 0.9,
                },
            ],
            "unknowns": ["Long-term private relationships"],
            "contradictions": [],
        },
    ]

    async def fake_llm(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return responses.pop(0)

    monkeypatch.setattr(service, "_run_json_llm", fake_llm)
    result = await service.research_reference(
        ReferenceIdentity(
            source_kind="public_person_reference",
            name="Reference",
        ),
        research_level="representative",
        target_language="English",
        search_port=_SearchPort(),
        fetch_port=_FetchPort(),
        force_refresh=True,
    )

    assert [item.dimension for item in result.evidence] == ["identity", "ordinary_baseline"]
    assert result.profile_dimensions["ordinary_baseline"] == [
        "Keeps ordinary exchanges understated."
    ]
    assert result.profile_dimensions["signature_markers"] == []
    assert result.volatility == "evolving"
    assert result.sources


@pytest.mark.asyncio
async def test_research_dossier_reports_unavailable_fetches(monkeypatch) -> None:
    async def fake_llm(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {"queries": ["Reference identity"]}

    monkeypatch.setattr(service, "_run_json_llm", fake_llm)
    result = await service.research_reference(
        ReferenceIdentity(
            source_kind="fictional_reference",
            name="Reference",
        ),
        research_level="full",
        target_language="English",
        search_port=_SearchPort(),
        fetch_port=_FetchPort(empty=True),
        force_refresh=True,
    )

    assert result.grounding_status == "unavailable"
    assert result.sufficient is False
    assert result.warning


@pytest.mark.asyncio
async def test_research_dossier_surfaces_fake_ip_compatibility_failure(monkeypatch) -> None:
    async def fake_llm(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {"queries": ["Reference identity"]}

    monkeypatch.setattr(service, "_run_json_llm", fake_llm)

    with pytest.raises(ReferenceFetchError) as exc_info:
        await service.research_reference(
            ReferenceIdentity(
                source_kind="fictional_reference",
                name="Reference",
            ),
            research_level="full",
            target_language="English",
            search_port=_SearchPort(),
            fetch_port=_FakeIpBlockedFetchPort(),
            force_refresh=True,
        )

    assert exc_info.value.code == "FAKE_IP_COMPATIBILITY_REQUIRED"


def test_source_fetch_prefers_independent_domains() -> None:
    sources = [
        ReferenceSource(
            source_id="source-1",
            url="https://example.com/one",
            domain="example.com",
            authority=0.9,
            directness=0.9,
        ),
        ReferenceSource(
            source_id="source-2",
            url="https://example.com/two",
            domain="example.com",
            authority=0.8,
            directness=0.8,
        ),
        ReferenceSource(
            source_id="source-3",
            url="https://example.org/three",
            domain="example.org",
            authority=0.5,
            directness=0.5,
        ),
    ]
    selected = retrieval._select_sources(sources, limit=2)
    assert [source.url for source in selected] == [
        "https://example.com/one",
        "https://example.org/three",
    ]


@pytest.mark.asyncio
async def test_full_dossier_requires_more_than_one_source_domain(monkeypatch) -> None:
    evidence = [
        _claim(index % 3 + 1, dimension, f"Details on {dimension}.")
        for index, dimension in enumerate(service._PROFILE_DIMENSIONS)
    ]
    responses = [
        {"queries": ["Reference profile", "Reference interview"]},
        {
            "canonical_identity": {
                "source_kind": "fictional_reference",
                "name": "Reference",
            },
            "identity_status": "verified",
            "volatility": "stable",
            "source_assessments": [_assessment(index) for index in (1, 2, 3)],
            "evidence": [_claim(1, "identity", "Reference is an author."), *evidence],
            "unknowns": [],
            "contradictions": [],
        },
    ]

    async def fake_llm(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return responses.pop(0)

    monkeypatch.setattr(service, "_run_json_llm", fake_llm)
    result = await service.research_reference(
        ReferenceIdentity(
            source_kind="fictional_reference",
            name="Reference",
        ),
        research_level="full",
        target_language="English",
        search_port=_SameDomainSearchPort(),
        fetch_port=_FetchPort(),
        force_refresh=True,
    )

    assert result.coverage == 1.0
    assert len(result.sources) >= 3
    assert result.sufficient is False
    assert result.grounding_status == "insufficient"


def test_reference_fingerprint_changes_with_work_identity() -> None:
    first = service.build_reference_fingerprint(
        ReferenceIdentity(
            source_kind="fictional_reference",
            name="孙悟空",
            work_title="西游记",
        )
    )
    second = service.build_reference_fingerprint(
        ReferenceIdentity(
            source_kind="fictional_reference",
            name="孙悟空",
            work_title="龙珠",
        )
    )

    assert first != second

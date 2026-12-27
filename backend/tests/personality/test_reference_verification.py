"""Offline verification exercises use fake web ports and a deterministic extractor."""

from __future__ import annotations

from typing import Any

import pytest

from magi.personality.reference_research import service
from magi.personality.reference_research.models import ReferenceIdentity
from magi.personality.reference_research.ports import ReferenceFetchError
from magi.personality.reference_research.retrieval import gather_documents

_PUBLIC = ReferenceIdentity(
    source_kind="public_person_reference",
    name="Blue",
    aliases=["蓝"],
    context="合川 @blue.sky",
)
_IDENTITY = "Blue @blue.sky is a public painter based in Hechuan."
_URL = "https://publisher.test/blue"
_PAGE = {"title": "Blue @blue.sky", "content": _IDENTITY}


class _Web:
    def __init__(self, pages: dict[str, Any], *, search: bool = False) -> None:
        self.pages = pages
        self.discovery = search
        self.urls: list[str] = []
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
        self.queries.append(query)
        if not self.discovery:
            return []
        batch = len(self.queries)
        return [
            {
                "url": f"https://host-{batch}-{i}.test/p",
                "title": "Blue @blue.sky",
                "snippet": _IDENTITY,
            }
            for i in range(limit)
        ]

    async def fetch(self, url: str, *, max_chars: int = 12000) -> dict[str, Any]:
        self.urls.append(url)
        result = self.pages.get(url, {"content": f"Unrelated article from {url}."})
        if isinstance(result, Exception):
            raise result
        return dict(result)


def _verdict() -> dict[str, Any]:
    return {
        "status": "verified",
        "confidence": 0.93,
        "canonical_identity": _PUBLIC.model_dump(),
        "supporting_source_ids": ["source-1"],
        "citations": [{"source_id": "source-1", "excerpt": _IDENTITY}],
        "source_assessments": [
            {
                "source_id": "source-1",
                "source_type": "first_party",
                "scope": "identity",
                "authority": 0.95,
                "directness": 0.9,
            }
        ],
    }


def _llm(monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> None:
    async def llm(**kwargs: Any) -> dict[str, Any]:
        if kwargs["request_kind"] == "personality:reference_query_planning":
            assert "private" not in str(kwargs["payload"])
            return {"queries": ["first interview", "private address", "speech"]}
        return payload

    monkeypatch.setattr(service, "_run_json_llm", llm)


@pytest.mark.asyncio
async def test_direct_citation_and_confirmed_account_are_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _verdict()
    payload["canonical_identity"]["context"] += ", painter"
    _llm(monkeypatch, payload)
    web = _Web({_URL: {"content": f"# Blue @blue.sky\n{_IDENTITY}"}}, search=True)
    result = await service.verify_reference_identity(
        _PUBLIC,
        target_language="Chinese",
        search_port=web,
        fetch_port=web,
        reference_urls=[_URL],
    )
    assert result.status == "verified" and not result.requires_confirmation
    assert result.canonical_identity == _PUBLIC
    assert result.reference_fingerprint == service.build_reference_fingerprint(_PUBLIC)
    assert result.sources[0].user_provided and result.sources[0].source_type == "first_party"
    assert web.urls[0] == _URL and result.sources[0].title == "Blue @blue.sky"
    assert all("合川 @blue.sky" in q for q in web.queries)
    assert any("蓝" in q for q in web.queries)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "no_evidence",
        "wrong_id",
        "wrong_quote",
        "uncertain",
        "community",
        "low_authority",
        "no_assessment",
        "wrong_account",
        "snippet_only",
        "no_subject",
        "missing_canonical",
    ],
)
async def test_model_cannot_verify_without_credible_cited_page(
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    payload = _verdict()
    page = dict(_PAGE)
    if reason == "no_evidence":
        payload["supporting_source_ids"] = []
    elif reason == "wrong_id":
        payload["citations"][0]["source_id"] = "missing"
    elif reason == "wrong_quote":
        payload["citations"][0]["excerpt"] = "A plausible but fabricated excerpt from this page."
    elif reason == "uncertain":
        payload["confidence"] = 0.33
    elif reason == "community":
        payload["source_assessments"][0]["source_type"] = "community"
    elif reason == "low_authority":
        payload["source_assessments"][0]["authority"] = 0.01
    elif reason == "no_assessment":
        payload["source_assessments"] = []
    elif reason == "wrong_account":
        page = {"content": "Blue @blue.sky2 also paints."}
        payload["citations"][0]["excerpt"] = page["content"]
    elif reason == "no_subject":
        page = {"content": "Restaurant menu and opening hours."}
        payload["citations"][0]["excerpt"] = page["content"]
    elif reason == "missing_canonical":
        payload["canonical_identity"] = None
    _llm(monkeypatch, payload)
    web = _Web({_URL: page}, search=True)
    result = await service.verify_reference_identity(
        _PUBLIC,
        target_language="English",
        search_port=web,
        fetch_port=web,
        reference_urls=[] if reason == "snippet_only" else [_URL],
    )
    assert result.status == "unverified" and result.warning and result.confidence == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"name": "Blue Sky"},
        {"context": "合川 @blue.sky2"},
        {"work_title": "New"},
        {"version": "2026"},
        {"source_kind": "fictional_reference"},
        {"aliases": ["A different Blue"]},
    ],
)
async def test_changed_subject_requires_confirmation_and_cannot_replace_selected_identity(
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, Any],
) -> None:
    payload = _verdict()
    payload["canonical_identity"].update(change)
    payload["identity_status"] = "verified"
    _llm(monkeypatch, payload)
    web = _Web({_URL: _PAGE})
    result = await service.verify_reference_identity(
        _PUBLIC,
        target_language="English",
        search_port=web,
        fetch_port=web,
        reference_urls=[_URL],
    )
    assert result.status == "ambiguous" and result.requires_confirmation
    assert result.canonical_identity != _PUBLIC
    dossier = await service.research_reference(
        _PUBLIC,
        research_level="representative",
        target_language="English",
        search_port=web,
        fetch_port=web,
        reference_urls=[_URL],
    )
    assert dossier.identity_status == "ambiguous" and dossier.identity_mismatch
    assert dossier.canonical_identity == _PUBLIC and not dossier.evidence
    assert dossier.reference_fingerprint == service.build_reference_fingerprint(_PUBLIC)
    assert dossier.warning and not dossier.sufficient


@pytest.mark.asyncio
async def test_research_includes_public_clues_not_contacts_even_in_planned_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _llm(monkeypatch, _verdict())
    identity = _PUBLIC.model_copy(update={"context": "合川 @blue.sky，联系 private@test.com"})
    web = _Web({})
    result = await service.research_reference(
        identity,
        research_level="representative",
        target_language="Chinese",
        search_port=web,
        fetch_port=web,
    )
    assert result.grounding_status == "unavailable"
    assert len(web.queries) == 4 and any("蓝" in query for query in web.queries)
    assert all("合川 @blue.sky" in query and "private" not in query for query in web.queries)


@pytest.mark.asyncio
async def test_link_failures_are_retained_and_later_queries_get_fetch_slots() -> None:
    pages = {
        "https://test.net/blocked": ReferenceFetchError("blocked", code="NETWORK_BLOCKED"),
        "https://test.net/blank": {},
        "https://test.net/deleted": {"status_code": 404, "content": _IDENTITY},
        _URL: {**_PAGE, "final_url": "https://final.test/blue", "content_truncated": True},
    }
    web = _Web(pages, search=True)
    sources, documents, _ = await gather_documents(["one", "two"], list(pages), web, web, limit=4)
    assert web.urls[:4] == list(pages)
    assert web.urls[4:] == ["https://host-1-0.test/p", "https://host-2-0.test/p"]
    assert all(s.fetch_status == "failed" and s.warnings for s in sources[:3])
    assert "NETWORK_BLOCKED" in sources[0].warnings[0]
    assert sources[3].truncated and sources[3].domain == "final.test"
    assert documents[0]["url"] == sources[3].final_url
    assert not any(d["source_id"] in {"source-1", "source-2", "source-3"} for d in documents)


@pytest.mark.asyncio
async def test_duplicate_content_and_redirects_are_not_independent() -> None:
    pages = {
        "https://mirror.test/a": {**_PAGE, "final_url": _URL + "?utm_source=search"},
        "https://mirror.test/b": {**_PAGE, "content": "Other page version.", "final_url": _URL},
        "https://mirror.test/c": dict(_PAGE),
    }
    web = _Web(pages)
    sources, documents, _ = await gather_documents([], list(pages), web, web, limit=4)
    assert len(documents) == 1 and len(sources) == 3
    assert all(s.warnings and s.fetch_status == "fetched" for s in sources[1:])


@pytest.mark.asyncio
async def test_unavailable_user_sources_report_each_failure_without_issuing_extraction() -> None:
    pages = {
        _URL: ReferenceFetchError("blocked", code="NETWORK_BLOCKED"),
        "https://test.net/blank": {},
    }
    web = _Web(pages)
    result = await service.verify_reference_identity(
        _PUBLIC,
        target_language="Chinese",
        search_port=web,
        fetch_port=web,
        reference_urls=list(pages),
    )
    assert result.status == "unverified" and result.warning
    assert len(result.sources) == 2 and all(s.warnings for s in result.sources)


@pytest.mark.asyncio
async def test_caveats_and_multiple_excerpts_can_still_establish_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _verdict()
    payload["source_assessments"][0].update(
        {
            "warnings": ["Archived 2007 report."],
            "scope": "event",
            "usable": True,
        }
    )
    payload["citations"] = [
        {"source_id": "source-1", "excerpt": "Blue @blue.sky is a public painter"},
        {"source_id": "source-1", "excerpt": "based in Hechuan."},
    ]
    _llm(monkeypatch, payload)
    web = _Web({_URL: {"title": "Archived profile", "content": _IDENTITY}})
    result = await service.verify_reference_identity(
        _PUBLIC,
        target_language="Chinese",
        search_port=web,
        fetch_port=web,
        reference_urls=[_URL],
    )
    assert result.status == "verified" and result.sources[0].warnings
    assert all(c["excerpt"] in result.sources[0].summary for c in payload["citations"])


@pytest.mark.asyncio
@pytest.mark.parametrize("provided", [True, False])
async def test_failed_search_is_visible_and_does_not_hide_supplied_links(
    monkeypatch: pytest.MonkeyPatch, provided: bool,
) -> None:
    class Blocked(_Web):
        async def search(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
            raise RuntimeError("private provider diagnostic")

    web = Blocked({_URL: _PAGE})
    _llm(monkeypatch, _verdict())
    links = [_URL] if provided else []
    verification = await service.verify_reference_identity(
        _PUBLIC, target_language="English", search_port=web, fetch_port=web, reference_urls=links,
    )
    assert verification.status == ("verified" if provided else "unverified")
    dossier = await service.research_reference(
        _PUBLIC, research_level="representative", target_language="English",
        search_port=web, fetch_port=web, reference_urls=links,
    )
    for output in (verification, dossier):
        assert output.discovery_status == "unavailable"
        assert [page.url for page in output.sources if page.fetch_status == "fetched"] == links
        assert "private provider diagnostic" not in output.model_dump_json()


@pytest.mark.asyncio
async def test_empty_success_and_mixed_search_results_remain_distinct() -> None:
    class Mixed(_Web):
        async def search(self, query: str, *, limit: int = 6) -> list[dict[str, Any]]:
            if query == "blocked":
                raise RuntimeError("blocked")
            return []

    web = Mixed({})
    for queries, expected in ((["ok"], "completed"), (["ok", "blocked"], "partial"), ([], None)):
        assert await gather_documents(queries, [], web, web, limit=4) == ([], [], expected)

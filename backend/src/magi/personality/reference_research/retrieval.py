"""Bounded, query-balanced discovery and fetch provenance for persona references."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from itertools import zip_longest
from typing import Any
from urllib.parse import urlsplit

from .evidence import document_key, site
from .identity import normalize
from .models import ReferenceDiscoveryStatus, ReferenceSource
from .ports import ReferenceFetchError, ReferenceFetchPort, ReferenceSearchPort


def _host(url: str) -> str | None:
    try:
        parsed = urlsplit(url)
        if (
            len(url) <= 2000
            and parsed.scheme in {"http", "https"}
            and parsed.hostname
            and len(parsed.hostname) <= 255
            and not parsed.username
            and not parsed.password
        ):
            return parsed.hostname
    except ValueError:
        pass
    return None


async def _search_all(
    queries: list[str],
    search_port: ReferenceSearchPort,
) -> tuple[list[dict[str, Any]], ReferenceDiscoveryStatus | None]:
    if not queries:
        return [], None
    results = await asyncio.gather(
        *(search_port.search(query, limit=6) for query in queries),
        return_exceptions=True,
    )
    batches = [batch[:6] for batch in results if isinstance(batch, list)]
    # Never return provider exceptions to the authoring client. An empty successful
    # result is distinct from a blocked provider, even if a supplied URL works.
    if not batches:
        return [], "unavailable"
    rows = [item for rank in zip_longest(*batches) for item in rank if isinstance(item, dict)]
    return rows, "completed" if len(batches) == len(queries) else "partial"


def _candidates(raw_results: list[dict[str, Any]], urls: list[str]) -> list[ReferenceSource]:
    results = [*({"url": url} for url in urls), *raw_results]
    candidates: list[ReferenceSource] = []
    seen: set[str] = set()
    for raw in results:
        url = str(raw.get("url") or raw.get("href") or raw.get("link") or "").strip()
        if url in seen:
            continue
        host = _host(url)
        user = url in urls
        if not host and not user:
            continue
        seen.add(url)
        candidates.append(
            ReferenceSource(
                source_id=f"source-{len(candidates) + 1}",
                url=url,
                domain=host or "",
                user_provided=user,
                source_type="user_provided" if user else "search_snippet",
                authority=0.0,
                directness=0.0,
            )
        )
    return candidates


def _select_sources(sources: list[ReferenceSource], limit: int) -> list[ReferenceSource]:
    selected: list[ReferenceSource] = []
    deferred: list[ReferenceSource] = []
    seen: set[str] = set()
    for source in sources:
        domain = site(source.url) if source.domain else ""
        if source.user_provided or domain not in seen:
            selected.append(source)
            seen.add(domain)
        else:
            deferred.append(source)
    return (selected + deferred)[:limit]


def _fetch_failure(result: Any) -> str | None:
    if isinstance(result, ReferenceFetchError) and result.code:
        return f"Fetch failed ({result.code[:80]})."
    if not isinstance(result, dict):
        return "Fetch failed or the page was blocked."
    status = result.get("status_code")
    if status is not None and (
        len(str(status)) != 3 or not str(status).isdecimal() or not 200 <= int(status) < 300
    ):
        return "Page returned an unsuccessful HTTP status."
    if not isinstance(result.get("content"), str) or not result["content"].strip():
        return "The page returned no readable text."
    return None


async def _fetch_sources(
    urls: list[str],
    fetch_port: ReferenceFetchPort,
) -> dict[str, Any]:
    eligible = [url for url in urls if _host(url)]
    fetched = await asyncio.gather(
        *(fetch_port.fetch(url, max_chars=12000) for url in eligible),
        return_exceptions=True,
    )
    return dict(zip(eligible, fetched, strict=True))


def _process_fetches(
    selected: list[ReferenceSource],
    fetched: dict[str, Any],
) -> list[dict[str, Any]]:
    documents: list[dict[str, Any]] = []
    pages: set[tuple[str, str, str]] = set()
    texts: set[str] = set()
    for source in selected:
        result = fetched.get(source.url)
        failure = _fetch_failure(result)
        if not isinstance(result, dict) or failure:
            source.warnings.append(failure or "Fetch failed.")
            continue
        final_url = str(result.get("final_url") or result.get("url") or source.url)
        host = _host(final_url)
        if not host:
            source.warnings.append("The final page URL is invalid.")
            continue
        source.final_url = final_url
        source.domain = host
        source.fetch_status = "fetched"
        source.retrieved_at = datetime.now(timezone.utc).isoformat()
        content = str(result["content"]).strip()
        source.title = str(result.get("title") or "").strip()[:500]
        if normalize(source.title) in {"", "user-provided source", "untitled"}:
            source.title = content.splitlines()[0].strip("# ")[:180]
        source.truncated = bool(result.get("content_truncated")) or len(content) > 12000
        content = content[:12000]
        source.summary = content[:1200]
        body = normalize(content)
        page = document_key(final_url)
        if body in texts or page in pages:
            source.warnings.append("Duplicate document. Not counted as independent evidence.")
            continue
        pages.add(page)
        texts.add(body)
        documents.append(
            {
                "source_id": source.source_id,
                "url": final_url,
                "title": source.title,
                "content": content,
                "truncated": source.truncated,
            }
        )
    if not documents and not any(s.user_provided for s in selected):
        for result in fetched.values():
            if isinstance(result, ReferenceFetchError) and result.code:
                raise result
    return documents


async def gather_documents(
    queries: list[str],
    reference_urls: list[str] | None,
    search_port: ReferenceSearchPort,
    fetch_port: ReferenceFetchPort,
    *,
    limit: int,
) -> tuple[list[ReferenceSource], list[dict[str, Any]], ReferenceDiscoveryStatus | None]:
    """Reserve slots for every submitted link before considering discovery results."""
    urls = list(dict.fromkeys(url.strip() for url in (reference_urls or []) if url.strip()))
    fetched, (results, discovery) = await asyncio.gather(
        _fetch_sources(urls, fetch_port),
        _search_all(queries, search_port),
    )
    candidates = _candidates(results, urls)
    selected = _select_sources(candidates, max(limit, len(urls) + 2))
    discoveries = [source.url for source in selected if not source.user_provided]
    fetched.update(await _fetch_sources(discoveries, fetch_port))
    return selected, _process_fetches(selected, fetched), discovery

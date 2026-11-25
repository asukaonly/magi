from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from magi.plugins import registry_client as registry_client_module
from magi.plugins.contracts import PluginRegistryIndex
from magi.plugins.dependency_installation import PluginInstallWorkflowTimeoutError
from magi.plugins.registry_client import (
    DEFAULT_REGISTRY_URL,
    DEFAULT_REPO_URL,
    PluginRegistryClient,
)
from magi.plugins.registry_client import PluginRegistrySnapshot


def _registry_payload(marker: str = "default") -> dict[str, Any]:
    return {
        "registry_version": "5",
        "repo_url": "https://github.com/example/magi-plugins.git",
        "plugins": [
            {
                "plugin_id": "chrome-history",
                "name": "Chrome History",
                "version": "0.1.0",
                "description": marker,
                "package_sha256": "a" * 64,
                "path": "chrome-history",
                "platforms": ["macos"],
            }
        ],
    }


class _FakeResponse:
    def __init__(
        self,
        payload: dict[str, Any],
        *,
        error: Exception | None = None,
        delay: float = 0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._payload = payload
        self._error = error
        self._delay = delay
        self.headers = dict(headers or {})

    async def __aenter__(self) -> _FakeResponse:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def aiter_bytes(self):
        yield json.dumps(self._payload).encode("utf-8")


class _FakeHttpClient:
    def __init__(
        self,
        *,
        payload: dict[str, Any] | None = None,
        error: Exception | None = None,
        delay: float = 0,
        calls: list[str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._payload = payload or _registry_payload()
        self._error = error
        self._delay = delay
        self._calls = calls
        self._headers = headers

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def stream(self, method: str, url: str) -> _FakeResponse:
        assert method == "GET"
        if self._calls is not None:
            self._calls.append(url)
        return _FakeResponse(
            self._payload,
            error=self._error,
            delay=self._delay,
            headers=self._headers,
        )


class _RawResponse:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        delay: float = 0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._chunks = chunks
        self._delay = delay
        self.headers = dict(headers or {})

    async def __aenter__(self) -> "_RawResponse":
        if self._delay:
            await asyncio.sleep(self._delay)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk


class _RawHttpClient:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        calls: list[str],
        delay: float = 0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._chunks = chunks
        self._calls = calls
        self._delay = delay
        self._headers = headers

    async def __aenter__(self) -> "_RawHttpClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def stream(self, method: str, url: str) -> _RawResponse:
        assert method == "GET"
        self._calls.append(url)
        return _RawResponse(
            self._chunks,
            delay=self._delay,
            headers=self._headers,
        )


def _snapshot(*, fingerprint: str = "a" * 64) -> PluginRegistrySnapshot:
    return PluginRegistrySnapshot(
        index=PluginRegistryIndex.model_validate(_registry_payload()),
        registry_url="https://example.test/registry.json",
        repo_url="https://github.com/example/magi-plugins.git",
        install_fingerprint=fingerprint,
        official_source=False,
    )


@pytest.mark.parametrize("registry_url,expected_url", [
    pytest.param(None, "https://raw.githubusercontent.com/asukaonly/magi-plugins/main/registry.json", id="default"),
    pytest.param("https://example.test/registry.json", "https://example.test/registry.json", id="custom"),
])
@pytest.mark.asyncio
async def test_fetch_index_falls_back_to_disk_cache_after_remote_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registry_url, expected_url,
) -> None:
    cache_path = tmp_path / "registry" / "index.json"
    options = {"cache_path": cache_path}
    if registry_url is not None:
        options["registry_url"] = registry_url
    calls = []
    warm_client = PluginRegistryClient(**options)
    monkeypatch.setattr(warm_client, "_http_client", lambda **kwargs: _FakeHttpClient(
        payload=_registry_payload("cached"), calls=calls,
    ))
    fresh = await warm_client.fetch_index(force=True)
    assert fresh.plugins[0].description == "cached"
    assert calls == [expected_url]
    assert cache_path.exists()

    cold_client = PluginRegistryClient(**options)
    monkeypatch.setattr(cold_client, "_http_client", lambda **kwargs: _FakeHttpClient(
        error=RuntimeError("rate limited"), calls=calls,
    ))
    recovered = await cold_client.fetch_index(force=True)
    assert recovered == fresh
    assert calls == [expected_url, expected_url]


@pytest.mark.parametrize("force", [False, True], ids=["regular", "forced"])
@pytest.mark.asyncio
async def test_concurrent_index_refreshes_share_one_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    force: bool,
) -> None:
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def controlled_download() -> bytes:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return json.dumps(_registry_payload("shared")).encode("utf-8")

    monkeypatch.setattr(client, "_download_remote_index", controlled_download)

    first = asyncio.create_task(client.fetch_index(force=force))
    await started.wait()
    second = asyncio.create_task(client.fetch_index(force=force))
    cached = asyncio.create_task(client.fetch_index())
    await asyncio.sleep(0)
    release.set()

    first_result, second_result, cached_result = await asyncio.gather(
        first,
        second,
        cached,
    )

    assert first_result is second_result
    assert second_result is cached_result
    assert first_result.plugins[0].description == "shared"
    assert calls == 1


@pytest.mark.asyncio
async def test_concurrent_forced_index_refreshes_share_one_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def controlled_download() -> bytes:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await release.wait()
            raise RuntimeError("registry unavailable")
        return json.dumps(_registry_payload("recovered")).encode("utf-8")

    monkeypatch.setattr(client, "_download_remote_index", controlled_download)

    first = asyncio.create_task(client.fetch_index(force=True))
    await started.wait()
    second = asyncio.create_task(client.fetch_index(force=True))
    await asyncio.sleep(0)
    release.set()

    failures = await asyncio.gather(first, second, return_exceptions=True)

    assert isinstance(failures[0], RuntimeError)
    assert failures[0] is failures[1]
    assert calls == 1

    recovered = await client.fetch_index(force=True)

    assert recovered.plugins[0].description == "recovered"
    assert calls == 2


@pytest.mark.asyncio
async def test_cancelled_index_waiter_does_not_cancel_shared_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    started = asyncio.Event()
    release = asyncio.Event()
    remote_cancelled = asyncio.Event()
    calls = 0

    async def controlled_download() -> bytes:
        nonlocal calls
        calls += 1
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            remote_cancelled.set()
            raise
        return json.dumps(_registry_payload("completed")).encode("utf-8")

    monkeypatch.setattr(client, "_download_remote_index", controlled_download)

    cancelled_waiter = asyncio.create_task(client.fetch_index(force=True))
    await started.wait()
    successful_waiter = asyncio.create_task(client.fetch_index(force=True))
    await asyncio.sleep(0)

    cancelled_waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled_waiter

    assert not remote_cancelled.is_set()
    release.set()

    result = await successful_waiter

    assert result.plugins[0].description == "completed"
    assert calls == 1
    assert not remote_cancelled.is_set()


@pytest.mark.asyncio
async def test_timed_out_index_waiter_does_not_cancel_shared_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    started = asyncio.Event()
    release = asyncio.Event()
    remote_cancelled = asyncio.Event()
    calls = 0

    async def controlled_download() -> bytes:
        nonlocal calls
        calls += 1
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            remote_cancelled.set()
            raise
        return json.dumps(_registry_payload("completed")).encode("utf-8")

    monkeypatch.setattr(client, "_download_remote_index", controlled_download)

    timed_out_waiter = asyncio.create_task(
        client.fetch_index(
            force=True,
            deadline_monotonic=asyncio.get_running_loop().time() + 0.05,
        )
    )
    await started.wait()
    successful_waiter = asyncio.create_task(client.fetch_index(force=True))
    await asyncio.sleep(0)

    with pytest.raises(PluginInstallWorkflowTimeoutError, match="workflow time limit"):
        await timed_out_waiter

    assert not remote_cancelled.is_set()
    release.set()

    result = await successful_waiter

    assert result.plugins[0].description == "completed"
    assert calls == 1
    assert not remote_cancelled.is_set()


@pytest.mark.asyncio
async def test_sequential_forced_index_refreshes_each_fetch_remote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    calls = 0

    async def versioned_download() -> bytes:
        nonlocal calls
        calls += 1
        return json.dumps(_registry_payload(str(calls))).encode("utf-8")

    monkeypatch.setattr(client, "_download_remote_index", versioned_download)

    first = await client.fetch_index(force=True)
    second = await client.fetch_index(force=True)

    assert first.plugins[0].description == "1"
    assert second.plugins[0].description == "2"
    assert calls == 2


@pytest.mark.asyncio
async def test_registry_index_download_has_a_total_deadline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry_client_module, "INDEX_TOTAL_TIMEOUT", 0.02)
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    cancelled = asyncio.Event()

    async def slow_download() -> bytes:
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.set()
        return b"unreachable"

    monkeypatch.setattr(client, "_download_remote_index", slow_download)

    with pytest.raises(TimeoutError, match="total download time limit"):
        await client.fetch_index(force=True)

    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_registry_index_timeout_falls_back_to_bound_disk_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry_client_module, "INDEX_TOTAL_TIMEOUT", 0.02)
    cache_path = tmp_path / "registry.json"
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=cache_path,
    )
    client._write_disk_cache(PluginRegistryIndex.model_validate(_registry_payload("cached")))

    async def slow_download() -> bytes:
        await asyncio.sleep(30)
        return b"unreachable"

    monkeypatch.setattr(client, "_download_remote_index", slow_download)

    index = await client.fetch_index(force=True)

    assert index.plugins[0].description == "cached"


@pytest.mark.asyncio
async def test_registry_index_rejects_oversized_content_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry_client_module, "MAX_REGISTRY_INDEX_BYTES", 16)
    client = PluginRegistryClient(registry_url="https://example.test/registry.json",
                                  cache_path=tmp_path / "registry.json")

    async def unexpected_body_read(self):
        pytest.fail("An oversized header must be rejected before reading the body")
        yield b""

    monkeypatch.setattr(_FakeResponse, "aiter_bytes", unexpected_body_read)
    monkeypatch.setattr(client, "_http_client", lambda **kwargs: _FakeHttpClient(
        headers={"content-length": "17"},
    ))
    with pytest.raises(ValueError, match="download limit"):
        await client.fetch_index(force=True)


@pytest.mark.asyncio
async def test_registry_index_rejects_oversized_chunked_body(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry_client_module, "MAX_REGISTRY_INDEX_BYTES", 16)
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda *, timeout=30: _FakeHttpClient(payload=_registry_payload()),
    )

    with pytest.raises(ValueError, match="download limit"):
        await client.fetch_index(force=True)


@pytest.mark.asyncio
async def test_registry_index_ignores_oversized_disk_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_path = tmp_path / "registry.json"
    client = PluginRegistryClient(registry_url="https://example.test/registry.json",
                                  cache_path=cache_path)
    expected = PluginRegistryIndex.model_validate(_registry_payload("cached"))
    client._write_disk_cache(expected)
    valid_envelope = cache_path.read_bytes()
    monkeypatch.setattr(registry_client_module, "MAX_REGISTRY_INDEX_BYTES", len(valid_envelope))
    assert client._read_disk_cache() == expected

    # Trailing whitespace keeps even the bounded prefix valid JSON. Only the
    # byte limit can reject this source-bound, schema-valid cache envelope.
    cache_path.write_bytes(valid_envelope + b" " * 10)
    monkeypatch.setattr(client, "_http_client", lambda **kwargs: _FakeHttpClient(
        error=RuntimeError("offline"),
    ))
    with pytest.raises(RuntimeError, match="offline"):
        await client.fetch_index(force=True)


@pytest.mark.asyncio
async def test_registry_disk_cache_cannot_cross_registry_authority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_path = tmp_path / "registry.json"
    custom_payload = _registry_payload("custom")
    custom_payload["repo_url"] = DEFAULT_REPO_URL
    custom_client = PluginRegistryClient(
        registry_url="https://mirror.example/registry.json",
        cache_path=cache_path,
    )
    monkeypatch.setattr(
        custom_client,
        "_http_client",
        lambda *, timeout=30: _FakeHttpClient(payload=custom_payload),
    )
    await custom_client.fetch_index(force=True)

    canonical_client = PluginRegistryClient(
        registry_url=DEFAULT_REGISTRY_URL,
        cache_path=cache_path,
    )
    monkeypatch.setattr(
        canonical_client,
        "_http_client",
        lambda *, timeout=30: _FakeHttpClient(error=RuntimeError("offline")),
    )

    with pytest.raises(RuntimeError, match="offline"):
        await canonical_client.fetch_snapshot(force=True)


@pytest.mark.asyncio
async def test_registry_disk_cache_rejects_legacy_unbound_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_path = tmp_path / "registry.json"
    cache_path.write_text(json.dumps(_registry_payload()), encoding="utf-8")
    client = PluginRegistryClient(
        registry_url=DEFAULT_REGISTRY_URL,
        cache_path=cache_path,
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda *, timeout=30: _FakeHttpClient(error=RuntimeError("offline")),
    )

    with pytest.raises(RuntimeError, match="offline"):
        await client.fetch_index(force=True)


def test_registry_index_enforces_plugin_count_boundary() -> None:
    payload = _registry_payload()
    template = payload["plugins"][0]
    payload["plugins"] = [
        {**template, "plugin_id": f"plugin-{index}", "path": f"plugin-{index}"}
        for index in range(4097)
    ]
    accepted = PluginRegistryIndex.model_validate({**payload, "plugins": payload["plugins"][:4096]})
    assert len(accepted.plugins) == 4096
    with pytest.raises(ValidationError) as exc:
        PluginRegistryIndex.model_validate(payload)
    assert [(error["loc"], error["type"]) for error in exc.value.errors()] == [
        (("plugins",), "too_long"),
    ]


@pytest.mark.asyncio
async def test_concurrent_tarball_fetches_share_one_remote_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda *, timeout=30: _RawHttpClient(
            [b"tarball"],
            calls=calls,
            delay=0.01,
        ),
    )

    results = await asyncio.gather(*(client._fetch_tarball(_snapshot()) for _ in range(20)))

    assert results == [b"tarball"] * 20
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_tarball_rejects_oversized_content_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry_client_module, "MAX_REGISTRY_TARBALL_BYTES", 4)
    client = PluginRegistryClient(registry_url="https://example.test/registry.json",
                                  cache_path=tmp_path / "registry.json")

    async def unexpected_body_read(self):
        pytest.fail("An oversized header must be rejected before reading the body")
        yield b""

    monkeypatch.setattr(_RawResponse, "aiter_bytes", unexpected_body_read)
    monkeypatch.setattr(client, "_http_client", lambda **kwargs: _RawHttpClient(
        [], calls=[], headers={"content-length": "5"},
    ))
    with pytest.raises(ValueError, match="download limit"):
        await client._fetch_tarball(_snapshot())


@pytest.mark.asyncio
async def test_tarball_rejects_oversized_chunked_body(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(registry_client_module, "MAX_REGISTRY_TARBALL_BYTES", 4)
    calls: list[str] = []
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda *, timeout=30: _RawHttpClient(
            [b"123", b"45"],
            calls=calls,
        ),
    )

    with pytest.raises(ValueError, match="download limit"):
        await client._fetch_tarball(_snapshot())


@pytest.mark.asyncio
async def test_tarball_cache_is_bound_to_registry_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    responses = iter([[b"first"], [b"second"]])
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda *, timeout=30: _RawHttpClient(
            next(responses),
            calls=calls,
        ),
    )

    first = await client._fetch_tarball(_snapshot(fingerprint="a" * 64))
    second = await client._fetch_tarball(_snapshot(fingerprint="b" * 64))

    assert first == b"first"
    assert second == b"second"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_tarball_download_is_cancelled_at_workflow_deadline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    cancelled = asyncio.Event()

    async def slow_download(_url: str) -> bytes:
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.set()
        return b"unreachable"

    monkeypatch.setattr(client, "_download_tarball", slow_download)

    with pytest.raises(RuntimeError, match="workflow time limit"):
        await client._fetch_tarball(
            _snapshot(),
            deadline_monotonic=asyncio.get_running_loop().time() + 0.02,
        )

    assert cancelled.is_set()


def _build_tarball_bytes(files: dict[str, bytes]) -> bytes:
    import io
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.type = tarfile.REGTYPE
            member.mode = 0o644
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


def test_repo_tarball_urls_prefer_archive_urls_and_codeload_without_github_api() -> None:
    urls = PluginRegistryClient._repo_tarball_urls(
        DEFAULT_REPO_URL,
        archive_urls=["https://mirror.example/magi-plugins-main.tar.gz"],
    )
    assert urls == [
        "https://mirror.example/magi-plugins-main.tar.gz",
        "https://codeload.github.com/asukaonly/magi-plugins/tar.gz/refs/heads/main",
        "https://github.com/asukaonly/magi-plugins/archive/refs/heads/main.tar.gz",
    ]
    assert all("api.github.com" not in url for url in urls)
    assert PluginRegistryClient._tarball_url(DEFAULT_REPO_URL) == (
        "https://codeload.github.com/asukaonly/magi-plugins/tar.gz/refs/heads/main"
    )


@pytest.mark.asyncio
async def test_fetch_snapshot_falls_back_to_mirror_without_claiming_official_authority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_path = tmp_path / "registry.json"
    mirror_url = "https://mirror.example/registry.json"
    mirror_payload = _registry_payload("from-mirror")
    mirror_payload["repo_url"] = DEFAULT_REPO_URL
    calls: list[str] = []

    class _PerUrlHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        def stream(self, method: str, url: str) -> _FakeResponse:
            assert method == "GET"
            calls.append(url)
            if url == DEFAULT_REGISTRY_URL:
                return _FakeResponse(mirror_payload, error=RuntimeError("primary unreachable"))
            return _FakeResponse(mirror_payload)

    client = PluginRegistryClient(
        registry_url=DEFAULT_REGISTRY_URL,
        fallback_registry_urls=[mirror_url],
        cache_path=cache_path,
    )
    monkeypatch.setattr(client, "_http_client", lambda **kwargs: _PerUrlHttpClient())

    snapshot = await client.fetch_snapshot(force=True)
    assert calls == [DEFAULT_REGISTRY_URL, mirror_url]
    assert snapshot.registry_url == mirror_url
    assert snapshot.official_source is False
    assert snapshot.index.plugins[0].description == "from-mirror"

    # Reloading from the persisted disk cache while offline must keep official_source=False.
    offline_client = PluginRegistryClient(
        registry_url=DEFAULT_REGISTRY_URL,
        fallback_registry_urls=[mirror_url],
        cache_path=cache_path,
    )
    monkeypatch.setattr(
        offline_client,
        "_http_client",
        lambda **kwargs: _FakeHttpClient(error=RuntimeError("offline")),
    )
    cached_snapshot = await offline_client.fetch_snapshot(force=True)
    assert cached_snapshot.registry_url == mirror_url
    assert cached_snapshot.official_source is False


@pytest.mark.asyncio
async def test_clone_plugin_prefers_per_plugin_archive_and_verifies_archive_sha256(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib

    archive_bytes = _build_tarball_bytes(
        {
            "chrome-history/plugin.toml": b"[plugin]\nid = 'chrome-history'\n",
            "chrome-history/plugin.py": b"print('ok')\n",
        }
    )
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    archive_url = "https://github.com/example/magi-plugins/releases/download/packages/chrome-history-0.1.0.tar.gz"
    payload = _registry_payload()
    payload["plugins"][0]["archive_url"] = archive_url
    payload["plugins"][0]["archive_sha256"] = archive_sha256
    index = PluginRegistryIndex.model_validate(payload)
    snapshot = PluginRegistrySnapshot(
        index=index,
        registry_url="https://example.test/registry.json",
        repo_url=index.repo_url,
        install_fingerprint="c" * 64,
        official_source=False,
    )
    calls: list[str] = []
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda **kwargs: _RawHttpClient([archive_bytes], calls=calls),
    )

    extracted = await client.clone_plugin(index.plugins[0], snapshot=snapshot, dest_dir=tmp_path / "dl")
    assert calls == [archive_url]
    assert (extracted / "plugin.toml").read_bytes() == b"[plugin]\nid = 'chrome-history'\n"


@pytest.mark.asyncio
async def test_clone_plugin_rejects_archive_sha256_mismatch_without_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive_bytes = _build_tarball_bytes({"chrome-history/plugin.toml": b"[plugin]\n"})
    archive_url = "https://github.com/example/magi-plugins/releases/download/packages/chrome-history-0.1.0.tar.gz"
    payload = _registry_payload()
    payload["plugins"][0]["archive_url"] = archive_url
    payload["plugins"][0]["archive_sha256"] = "0" * 64
    index = PluginRegistryIndex.model_validate(payload)
    snapshot = PluginRegistrySnapshot(
        index=index,
        registry_url="https://example.test/registry.json",
        repo_url=index.repo_url,
        install_fingerprint="d" * 64,
        official_source=False,
    )
    calls: list[str] = []
    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(
        client,
        "_http_client",
        lambda **kwargs: _RawHttpClient([archive_bytes], calls=calls),
    )

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        await client.clone_plugin(index.plugins[0], snapshot=snapshot, dest_dir=tmp_path / "dl")
    assert calls == [archive_url]


@pytest.mark.asyncio
async def test_clone_plugin_falls_back_to_codeload_when_per_plugin_archive_returns_404(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    repo_tarball = _build_tarball_bytes(
        {
            "magi-plugins-main/chrome-history/plugin.toml": b"[plugin]\nid = 'chrome-history'\n",
        }
    )
    archive_url = "https://github.com/example/magi-plugins/releases/download/packages/chrome-history-0.1.0.tar.gz"
    codeload_url = "https://codeload.github.com/example/magi-plugins/tar.gz/refs/heads/main"
    payload = _registry_payload()
    payload["plugins"][0]["archive_url"] = archive_url
    index = PluginRegistryIndex.model_validate(payload)
    snapshot = PluginRegistrySnapshot(
        index=index,
        registry_url="https://example.test/registry.json",
        repo_url=index.repo_url,
        install_fingerprint="e" * 64,
        official_source=False,
    )
    calls: list[str] = []

    class _FallbackHttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        def stream(self, method: str, url: str):
            assert method == "GET"
            calls.append(url)
            if url == archive_url:
                req = httpx.Request("GET", url)
                resp = httpx.Response(404, request=req)
                return _FakeResponse({}, error=httpx.HTTPStatusError("not found", request=req, response=resp))
            return _RawResponse([repo_tarball])

    client = PluginRegistryClient(
        registry_url="https://example.test/registry.json",
        cache_path=tmp_path / "registry.json",
    )
    monkeypatch.setattr(client, "_http_client", lambda **kwargs: _FallbackHttpClient())

    extracted = await client.clone_plugin(index.plugins[0], snapshot=snapshot, dest_dir=tmp_path / "dl")
    assert calls == [archive_url, codeload_url]
    assert (extracted / "plugin.toml").read_bytes() == b"[plugin]\nid = 'chrome-history'\n"

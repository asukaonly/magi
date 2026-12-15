"""Exercise the registered worker surface, including JSON transport boundaries."""

from types import SimpleNamespace

import pytest
from test_process_runtime import plugin_setup as plugin_setup
from magi_plugin_sdk import Plugin
from magi_plugin_sdk.objects import MAX_OBJECT_BYTES, OBJECT_CHUNK_BYTES
from magi_plugin_sdk.transport import decode, encode
from magi_plugin_sdk.worker_catalog import WorkerCatalog

from magi.plugins.object_proxy import ObjectStoreProxy


REF = {"object_id": "id", "version": "v1", "evidence": {"location": "river"}}


class Store:
    def __init__(self, data: bytes | None) -> None:
        self.data = data

    async def read(self, ref):
        assert ref == REF
        return (self.data, "image/jpeg") if self.data is not None else None

    async def release(self, ref):
        assert ref == REF
        return "retained"


class Worker:
    def __init__(self, store):
        plugin = Plugin()
        plugin.get_sources = lambda: [("photos", SimpleNamespace(object_store=store), None)]
        self.catalog = WorkerCatalog(plugin)
        self.source = self.catalog.describe()["get_sources"][0]

    async def iter_stream(self, target, ref):
        async for item in self.catalog.method(target, "stream")(ref):
            yield decode(encode(item))

    async def invoke(self, target, method, ref):
        return await self.catalog.method(target, method)(ref)


@pytest.mark.asyncio
async def test_registration_and_pull_stream_round_trip():
    store = Store(b"x" * (5 * OBJECT_CHUNK_BYTES + 1))
    worker = Worker(store)
    descriptor = worker.source
    proxy = ObjectStoreProxy(worker, descriptor["target"], descriptor["object_store"])
    assert await proxy.read(REF) == (store.data, "image/jpeg")
    assert await proxy.release(REF) == "retained"
    assert store.data
    store.data = None
    assert await proxy.read(REF) is None
    with pytest.raises(PermissionError):
        worker.catalog.method(descriptor["object_store"], "read")
    with pytest.raises(ValueError, match="does not belong"):
        ObjectStoreProxy(worker, "get_sources:1", descriptor["object_store"])


def test_incomplete_source_store_rejected_at_registration():
    with pytest.raises(ValueError, match="read and release"):
        Worker(object())


@pytest.mark.asyncio
@pytest.mark.parametrize("items", [
    [("1", "image/jpeg")], [(MAX_OBJECT_BYTES + 1, "image/jpeg")],
    [(1, "image/jpeg")], [(1, "image/jpeg"), b"overrun"],
    [(1, "image/jpeg"), b"x", b""], [(1, "image/jpeg"), "path"],
])
async def test_rejects_invalid_or_truncated_worker_replies(items):
    closed = []

    async def blocks(*_):
        try:
            for item in items:
                yield item
        finally:
            closed.append(True)

    proxy = ObjectStoreProxy(SimpleNamespace(iter_stream=blocks), "get_sources:0", "object-store:0")
    with pytest.raises(ValueError):
        await proxy.read(REF)
    assert closed


@pytest.mark.asyncio
async def test_registered_store_across_real_worker(plugin_setup):
    from pathlib import Path
    from magi.plugins.process_runtime import ProcessPluginProxy
    from test_process_runtime import PLUGIN

    manifest, _, _ = plugin_setup
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + """
class ObjectStore:
    async def read(self, ref):
        return ref['object_id'].encode() * 2000000, 'image/png'
    async def release(self, ref):
        return 'retained'
Source.object_store = ObjectStore()
""")
    owner = ProcessPluginProxy(*plugin_setup)
    try:
        _, source, _ = owner.get_sources()[0]
        assert await source.object_store.read(REF) == (b"id" * 2000000, "image/png")
        assert await source.object_store.release(REF) == "retained"
        assert not owner._pending
    finally:
        await owner.shutdown()

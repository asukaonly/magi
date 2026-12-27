"""Real ingestion journal, L1, timeline and public asset router under revocation."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch
from magi_plugin_sdk.sources import SourceSpec
from PIL import Image

from magi.api.routers import timeline
from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.awareness.source_forgetting import forget_source_evidence
from magi.awareness.source_objects import SourceObjects
from magi.media.objects import EventImage
from magi.plugins.sources import SourceRegistry
from magi.timeline import assets
from magi.timeline.service import TimelineService

from test_source_ingestion import NotesSource, owner, setup_runtime, sync


class ImageSource(NotesSource):
    async def build_output(self, item):
        output = await super().build_output(item)
        output.domain_payload["media_object"] = {"kind": "image", "role": "photo", "location": "River"}
        return output


def register(registry, source):
    spec = SourceSpec(
        source_id="bound-source", display_name="Images",
        metadata={"connection_id": "account-a", "source_type": "notes", "local_source_id": source.source_id},
    )
    return registry.register("notes", spec.source_id, source, spec)


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke", [
    "forget", "delete", "disable", "unbind", "replace", "scope", "disconnect", "during_preview",
])
async def test_public_asset_and_revocation(tmp_path, monkeypatch, revoke):
    connection = owner()
    source = ImageSource(connection, tmp_path)
    source.batch = SourceChangeBatch(changes=[source.batch.changes[0]], next_cursor="first")
    photo = BytesIO()
    Image.new("RGB", (800, 400)).save(photo, format="JPEG")
    data = (photo.getvalue(), "image/jpeg")
    provider = SimpleNamespace(read=AsyncMock(return_value=data), release=AsyncMock(return_value="retained"))
    source.object_store = provider
    registry = SourceRegistry()
    dispose = register(registry, source)
    memory, contrib, _ = await setup_runtime(tmp_path, {"account-a": source})
    connections = SimpleNamespace(get=lambda _: connection, collector_binding=lambda *_: None)
    journal = contrib.source_store
    objects = SourceObjects(registry, connections, journal)
    journal.on_object_release = objects.release
    service = TimelineService(memory, source_objects=objects)
    app = FastAPI()
    app.include_router(_build_public_router(timeline.timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]),
                       prefix="/api/timeline")
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    monkeypatch.setattr(timeline, "get_timeline_service", lambda: service)
    try:
        await sync(contrib)
        assert objects.source_types() == ["notes"]
        event, = await memory.l1.query_events(source_filters=["notes"], limit=10)
        image = EventImage.from_event(event)
        assert image
        path = f"/api/timeline/asset/{quote(image.asset_ref, safe='')}"
        preview = f"/api/timeline/asset/{quote('thumbnail://256/' + image.asset_ref, safe='')}"
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers={"x-magi-client-id": "local-owner"},
        ) as client:
            account = {"source": "notes", "source_connection_id": connection.connection_id}
            records = await client.get("/api/memory/l1/source-records", params=account)
            assert records.status_code == 200
            record, = records.json()["items"]
            assert record["presentation"]["image"] == {
                "event_id": image.event_id, "source": "notes", "connection_id": connection.connection_id,
                "asset_ref": image.asset_ref,
            }
            forged = path[:-1] + ("1" if path[-1] != "1" else "2")
            assert (await client.get(forged)).status_code == 404
            assert (await client.get(preview[:-1] + forged[-1])).status_code == 404
            provider.read.assert_not_called()
            received = await client.get(path)
            assert received.status_code == 200 and received.content == data[0]
            assert received.headers["cache-control"] == "private, no-store"
            assert provider.read.await_args.args[0] == {
                "object_id": "one", "version": "v1", "evidence": source.batch.changes[0].payload,
            }
            small = await client.get(preview)
            assert small.status_code == 200 and small.headers["content-type"] == "image/jpeg"
            assert small.headers["cache-control"] == "private, no-store"
            with Image.open(BytesIO(small.content)) as rendered:
                assert rendered.size == (256, 128)
            provider.read.reset_mock()

            if revoke == "during_preview":
                render = assets.thumbnail

                async def revoke_during_preview(data, *, edge):
                    result = await render(data, edge=edge)
                    dispose()
                    return result

                monkeypatch.setattr(assets, "thumbnail", revoke_during_preview)
                assert (await client.get(preview)).status_code == 404
                provider.read.assert_awaited_once()
                provider.read.reset_mock()
            elif revoke == "forget":
                await forget_source_evidence(journal, [image.event_id], set())
            elif revoke == "delete":
                source.batch = SourceChangeBatch(changes=[SourceChange(
                    object_id="one", operation="delete", version="v2",
                )], next_cursor="delete")
                await sync(contrib)
            elif revoke == "disable":
                connection = connection.model_copy(update={"enabled": False})
            elif revoke == "scope":
                connection = connection.model_copy(update={"settings": {"sources": {"notes": {"allow_query": False}}}})
                source.connection = connection
            elif revoke == "disconnect":
                await journal.disconnect_connection(connection.connection_id)
            elif revoke == "unbind":
                dispose()
            elif revoke == "replace":
                async def replace_during_read(ref):
                    dispose()
                    return data
                provider.read.side_effect = replace_during_read

            assert (await client.get(path)).status_code == 404
            assert (await client.get(preview)).status_code == 404
            if revoke in {"forget", "delete"}:
                provider.release.assert_awaited_once_with({"object_id": "one", "version": "v1", "evidence": {}})
            if revoke != "replace":
                provider.read.assert_not_called()
    finally:
        await memory.shutdown()

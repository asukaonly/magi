"""Verify host-selected records across source resolution, ranking and final projection."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from _shared.personal_retrieval import local_event, local_payload, make_source, setup_service
from magi.core.record_selection import RecordAccess, RecordSelection, RecordSource
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.retained_scope import current_retained_scope
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.memory.unified_store import MemoryStoreTuning
from magi.plugins import provider


def _use(*, chat=False, available=True):
    selection = RecordSelection(
        include_chat=chat, sources=(RecordSource(connection_id="work", source_name="mail", connection_revision=2),),
        start=100, end=200,
    )
    return UseContext.capture(
        owner_id="u", sender_ref="u", persona_id=None, purpose="lookup", visibility_scope=OWNER_PRIVATE,
        records=RecordAccess.resolve(selection, lambda _: "mail" if available else None),
    )


@pytest.mark.asyncio
async def test_revalidate_connection_and_enabled_source_without_live_access(tmp_path, monkeypatch):
    _, registry, connections = setup_service(tmp_path, local_payload())
    source = make_source(registry, connections)
    monkeypatch.setattr(provider, "resolve_source_registry", lambda: registry)
    monkeypatch.setattr(provider, "resolve_plugin_manager", lambda: SimpleNamespace(connection_store=connections))
    choice = RecordSource(connection_id="work", source_name="mail", connection_revision=0)
    assert provider.resolve_record_source(choice) == "mail"
    assert not provider.resolve_record_source(choice.model_copy(update={"connection_id": "other"}))
    assert not provider.resolve_record_source(choice.model_copy(update={"source_name": "calendar"}))
    from magi.plugins.connections import ConnectionNotFoundError

    class Removed:
        def get(self, connection_id: str):
            raise ConnectionNotFoundError(connection_id)

    with monkeypatch.context() as removed:
        removed.setattr(provider, "resolve_plugin_manager", lambda: SimpleNamespace(connection_store=Removed()))
        assert provider.resolve_record_source(choice) is None
    active = connections["work"]
    for updates in ({"enabled": False}, {"revision": 1}, {"settings": {"sources": {"mail": {"enabled": False}}}}):
        connections["work"] = source.connection = active.model_copy(update=updates)
        assert not provider.resolve_record_source(choice)
    source.query_source.assert_not_awaited()


@pytest.fixture
async def retrieval(tmp_path):
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    memory = build_memory_store(
        persist_dir=str(tmp_path), l1_db_path=str(tmp_path / "l1.db"), memory_db_path=path,
        enable_l0=False, enable_l2=False, enable_l3=False, enable_l4=False,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, async_embeddings=False),
    )
    await memory.initialize()
    try:
        yield HybridRetrievalService(memory)
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["search", "read", "page", "archive", "preview", "as_of"])
async def test_record_boundary_intersects_before_every_search(mode, retrieval):
    requested = RetrievalQuery(
        query="decisions", user_id="u", read_event_id="a" if mode == "read" else None,
        time_range={"as_of": 180} if mode == "as_of" else {"start": 120, "end": 300},
        archive_cursor="cursor" if mode == "archive" else None, page_offset=3 if mode == "page" else 0,
    )

    async def search(q):
        scope = current_retained_scope()
        assert scope
        row = {**local_event(), "user_id": "u"}
        assert scope.allows(row) and not scope.allows({**local_event("home"), "user_id": "u"})
        assert not scope.allows({**row, "timestamp": 200})
        if mode != "as_of":
            assert q.time_range["start"] == 120 and 199.9999 < q.time_range["end"] < 200
        else:
            assert q.time_range == {"as_of": 180}
        return RetrievalPayload()

    retrieval._query = AsyncMock(side_effect=search)
    retrieval._preview = AsyncMock(side_effect=search)
    with bind_use(_use()):
        read = retrieval.preview if mode == "preview" else retrieval.query
        await read(requested)
        for other in [{"start": 210}, {"end": 90}, {"as_of": 210}]:
            result = await read(replace(requested, time_range=other))
            assert result.trace["outside_record_selection"]
        assert retrieval._preview.await_count == int(mode == "preview")
        assert retrieval._query.await_count == int(mode != "preview")
    assert current_retained_scope() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("chat", [True, False])
async def test_one_turn_intersection_ignores_model_hints_and_never_performs_live_reads(tmp_path, chat):
    rows = [
        {**local_event(), "user_id": "u"},
        {**local_event("other", "Hidden mailbox"), "user_id": "u"},
        {**local_event(text="Too late"), "user_id": "u", "timestamp": 200, "event_id": "later"},
        {"source": "chat", "content": "Travel by train", "user_id": "u", "event_id": "msg", "timestamp": 150,
         "evidence_class": "user_self_report"},
    ]
    service, registry, connections = setup_service(tmp_path, local_payload(rows, account_hint="other"))
    source = make_source(registry, connections)
    request = RetrievalQuery(user_id="u", query="travel")
    with bind_use(_use(chat=chat)):
        recall = (await service.retrieve(request))["recall"]
        assert {row["memory_ref"] for row in recall["findings"]} == ({"event-work", "msg"} if chat else {"event-work"})
        assert recall["access"]["permitted"] == "selected_records"
        assert recall["access"]["available_sources"] == 1
        assert "Hidden mailbox" not in str(recall) and "Too late" not in str(recall)
        assert not (await service.retrieve(request, source_scope={"account": "other"}))["recall"]["findings"]
        with pytest.raises(PermissionError):
            await service.retrieve(request, retrieval_policy="verify_source")
    source.query_source.assert_not_awaited()


@pytest.mark.asyncio
async def test_unavailable_selection_cannot_fall_back_to_all_records_or_assert_absence(tmp_path):
    service, _, _ = setup_service(tmp_path, local_payload([local_event()]))
    with bind_use(_use(available=False)):
        recall = (await service.retrieve(RetrievalQuery(user_id="u", query="travel")))["recall"]
        assert not recall["findings"] and not recall["access"]["checked"]
        assert recall["access"]["available_sources"] == 0
        assert recall["coverage"]["reason"] == "selected_source_unavailable"
        assert not recall["coverage"]["can_claim_total"]
        assert recall["answering_hints"]["must_not_claim_absence"]
    service.memory.query.assert_not_awaited()

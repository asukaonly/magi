"""Private originals and cache partitions are selected by the host, never by a query DTO."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.config import get_config
from magi.memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from magi.memory.hybrid_retrieval.models import RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.personal_history import PersonalHistory
from magi.memory.recall_events import read_recall_event, recall_event_filter
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use, current_use


def test_real_reply_receipt_is_not_interchangeable_with_an_import():
    from magi.events.events import EventTypes
    from magi.memory.use_context import native_chat

    row = dict(source="chat", author_type="assistant", event_type=EventTypes.AI_RESPONSE,
               memory_domain="external_activity", source_item_id="m", idempotency_key="m")
    assert native_chat(row)
    for changes in [dict(idempotency_key="different"), dict(author_type="user"),
                    dict(metadata_json={"history_import": {}}), dict(metadata_json={"source_connection_id": "a"}),
                    dict(source="history_import"), dict(event_type="untrusted")]:
        assert not native_chat({**row, **changes})


def _private():
    return UseContext.capture(
        owner_id="u", sender_ref="u", persona_id="p", purpose="chat", visibility_scope=OWNER_PRIVATE,
    )


@pytest.mark.asyncio
async def test_non_owner_never_reads_by_id_or_reopens_a_private_snapshot():
    private = _private()
    memory = SimpleNamespace(l1=SimpleNamespace(query_events=AsyncMock(side_effect=AssertionError("read"))))
    request = RetrievalQuery(user_id="u", query="location", read_event_id="prior")
    record = dict(event_id="prior", user_id="u", source="chat", l1_retrieval_scope="fact_authoritative")
    history = PersonalHistory(memory, user_id="u", client_id="local-owner")
    assert history.allowed(record)
    for denied in [replace(private, sender_ref="visitor"), replace(private, owner_id="other"),
                   replace(private, visibility_scope="thread:public"), replace(private, purpose="thread")]:
        with bind_use(denied):
            assert not history.allowed(record)
            assert not recall_event_filter(request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)(record)
            assert not (await read_recall_event(memory, request)).l1_events
            service = HybridRetrievalService.__new__(HybridRetrievalService)
            service._query = AsyncMock(side_effect=AssertionError("planning"))
            assert not (await service.query(request)).l1_events
            assert not (await service.preview(request)).l1_events
            with pytest.raises(PermissionError), bind_use(private):
                pytest.fail("Nested impersonation")
    assert current_use() is None
    memory.l1.query_events.assert_not_called()


@pytest.mark.asyncio
async def test_reference_lookup_narrows_metadata_and_rechecks_live_policy(monkeypatch):
    cfg = get_config().model_copy(deep=True)
    monkeypatch.setattr("magi.memory.use_context.get_config", lambda: cfg)
    use = _private()
    row = dict(event_id="id", user_id="u", source="chat", content="one", l1_retrieval_scope="fact_authoritative")
    request = RetrievalQuery(user_id="u", query="location", read_event_id="id", is_local_llm=True)
    with bind_use(use):
        accept = recall_event_filter(request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
        assert accept(row)
        for fields in [{"visibility_scope":"thread:family"}, {"memory_owner_user_id":"x"}, {"owner_id":"x"}]:
            assert not accept({**row, "metadata_json": fields})
            assert not accept({**row, **fields})
        assert not accept({**row, "user_id":"other"})
        assert not use.permits_private("u", "other-persona")
        await use.recheck()
        cfg.agent.memory.owner_channel_refs.append("a" * 64)
        assert not accept(row)
        with pytest.raises(RuntimeError, match="authorization"):
            await use.recheck()
        # A fresh snapshot with identical settings still invalidates the in-flight grant.
        cfg.agent.memory.owner_channel_refs.clear()
        cfg = cfg.model_copy(deep=True)
        assert not use.current()


@pytest.mark.asyncio
async def test_external_scope_is_attached_to_the_authorized_operation_only(monkeypatch, runtime_paths_with_schema):
    from magi.memory.hybrid_retrieval.models import RetrievalPayload
    from magi.memory.hybrid_retrieval.retained_scope import current_retained_scope
    from magi.memory.use_context import model_lookup

    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "query_only")
    use = _private()
    chat = {"user_id": "u", "source": "chat"}
    external = [
        {**chat, "metadata_json": {"history_import": {"confirmed_role": "self"}}},
        {**chat, "memory_domain": "external_activity"}, {**chat, "source": "diary"},
    ]
    request = RetrievalQuery(user_id="u", query="old records")
    service = HybridRetrievalService(SimpleNamespace(
        l1=None, l2=None, l3=None, l4=None, memory_db_path=runtime_paths_with_schema.memory_db_path,
    ))
    prior = replace(request, query="When I lost my key, what did you reply?")

    async def search(q):
        scope = current_retained_scope()
        if current_use().allows_external and q.query != prior.query:
            assert scope is None
            assert not q.source_filters
        else:
            assert scope and scope.allows(chat)
            assert not any(scope.allows(row) for row in external)
            assert q.source_filters == ["chat"]
        return RetrievalPayload()

    service._query = AsyncMock(side_effect=search)
    with pytest.raises(PermissionError):
        async with model_lookup("u"):
            pytest.fail("Unbound tool")
    for explicit in (False, True):
        with bind_use(replace(use, explicit_lookup=explicit)):
            await service.query(request)
            assert not current_use().allows_external
            await service.query(replace(request, source_filters=["diary"]))
            with pytest.raises(PermissionError):
                async with model_lookup("other"):
                    pytest.fail("Wrong owner")
            async with model_lookup("u") as active:
                assert active.allows_external == explicit
                await service.query(request)
            assert current_use().purpose == "chat" and not current_use().allows_external
    assert service._query.await_count == 4
    assert not request.source_filters
    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "chat_association")
    automatic = _private()
    assert not use.current() and use.cache_partition != automatic.cache_partition
    assert all(automatic.allows_event(row) for row in external)
    assert not any(replace(automatic, purpose="reflection").allows_event(row) for row in external)
    with bind_use(automatic):
        async with model_lookup("u"):
            await service.query(request)
            await service.query(prior)
            assert not (await service.query(replace(prior, source_filters=["diary"]))).l1_events
    assert service._query.await_count == 6


@pytest.mark.asyncio
async def test_profile_checks_every_original_before_mixing_assertions(monkeypatch, runtime_paths_with_schema):
    from _shared.memory_events import correct_original
    from magi.memory.portrait.authorized import authorized_assertions

    def item(*ids):
        return dict(entity_id="user:u", entity_type="user", evidence_events=list(ids))

    rows = [item("chat"), item("chat", "external"), item("removed"), item("corrected"), item(),
            {**item("chat"), "entity_id": "user:v"}, {**item(), "source_domain": "settings_profile"}]
    await correct_original(runtime_paths_with_schema.memory_db_path, "corrected")
    events = [dict(user_id="u", source=source, event_id=key, content="checked", timestamp=1,
                   event_type="message", l1_retrieval_scope="fact_authoritative")
              for key, source in (("chat", "chat"), ("external", "diary"), ("corrected", "chat"))]
    memory = SimpleNamespace(
        l1=SimpleNamespace(fetch_events=AsyncMock(return_value=events)),
        memory_db_path=str(runtime_paths_with_schema.memory_db_path),
        l2=SimpleNamespace(list_current_assertions=AsyncMock(return_value=rows)),
    )
    for mode, indexes in [("query_only", [6, 0]), ("chat_association", [6, 0, 1])]:
        monkeypatch.setattr(get_config().agent.memory, "external_memory_use", mode)
        use = _private()
        with bind_use(use):
            assert await authorized_assertions(memory, "u") == [rows[i] for i in indexes]
        with bind_use(replace(use, purpose="thread")):
            assert not await authorized_assertions(memory, "u")
    assert memory.l1.fetch_events.await_count == 2


@pytest.mark.parametrize(("query", "requested", "bare"), [
    ("你当时怎么回的？", True, True),
    ("你当时怎么回我的？", True, True),
    ("我说面试没过，你当时回了什么？", True, False),
    ("上次我说卡住的时候你是怎么回答我的？", True, False),
    ("What did you reply?", True, True),
    ("How did you respond to my last message?", True, False),
    ("你是怎么回家的？", False, False),
    ("别看你当时怎么回我的，先看日记。", False, False),
    ("把「你当时怎么回我的」翻译成英文。", False, False),
])
def test_reply_questions_cannot_be_inferred_from_quoted_or_unrelated_text(query, requested, bare):
    from magi.memory.evidence.recall import missing_reply_anchor, requests_prior_reply

    assert requests_prior_reply(query) is requested
    assert missing_reply_anchor(query) is bare

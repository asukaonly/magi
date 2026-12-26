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

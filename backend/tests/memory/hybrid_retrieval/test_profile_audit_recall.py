"""Settings patches can back a current assertion without becoming standalone answers."""

import sqlite3

import pytest

from magi.memory.evidence import L1RetrievalScope, USER_VISIBLE_L1_RETRIEVAL_SCOPES
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.recall_citations import visible_citations
from magi.memory.recall_events import govern_summary_evidence, recall_event_filter
from magi.memory.retrieval_projection import project_historical_recall
from magi.user_profile.command_service import UserProfileCommandService
from magi.user_profile.models import ProfileUpdatePatch
from magi.user_profile.projection_builder import UserProfileProjectionBuilder
from magi.user_profile.projection_repository import UserProfileProjectionRepository
from magi.user_profile.query_service import UserProfileQueryService


def _profile_command(memory):
    memory.store_governed_l1_event = memory.l1.store
    return UserProfileCommandService(
        unified_memory=memory,
        query_service=UserProfileQueryService(
            repository=UserProfileProjectionRepository(memory.l2.db_path),
            builder=UserProfileProjectionBuilder(memory.l2),
        ),
    )


async def _set_address(command, value):
    return await command.update_from_settings(ProfileUpdatePatch(preferred_form_of_address=value), user_id="u1")


async def test_current_setting_has_a_readable_backlink_but_only_its_assertion_can_be_cited(historical_memory):
    memory = historical_memory
    command = _profile_command(memory)
    assert (await _set_address(command, "小舟")).preferred_form_of_address == "小舟"
    current, = await memory.l2.list_current_assertions(entity_id="user:u1")
    ref, = current["evidence_events"]
    audit = await memory.l1.get_user_visible_event(ref)
    assert audit["source"] == "settings_profile"
    assert audit["l1_retrieval_scope"] == "source_backlink_only"
    assert audit["evidence_class"] == "user_self_report"
    assert "小舟" in audit["content"]

    assertion = {"feedback_ref": "assertion:" + current["assertion_id"], "record_revision": current["updated_at"]}
    original = {"feedback_ref": "event:" + ref}
    items = [original, assertion, {"feedback_ref": "event:old-name"}]
    assert await visible_citations(memory, items, user_id="u1", is_local=True) == items[1:]
    assert not await visible_citations(memory, items, user_id="u2", is_local=True)
    assert not (await _set_address(command, "")).preferred_form_of_address
    assert not await visible_citations(memory, [assertion, original], user_id="u1", is_local=True)
    assert await memory.l1.get_user_visible_event(ref) == audit


@pytest.mark.parametrize("mode", ["exact_fact", "episode_recall", "event_stream"])
async def test_persisted_profile_edits_cannot_return_as_originals_or_summary_evidence(historical_memory, tmp_path, mode):
    memory = historical_memory
    command = _profile_command(memory)
    await _set_address(command, "codename")
    current, = await memory.l2.list_current_assertions(entity_id="user:u1")
    ref, = current["evidence_events"]
    await _set_address(command, None)
    # Previously stored edits carry the same scope as ordinary first-person reports.
    with sqlite3.connect(tmp_path / "l1.db") as db:
        db.execute("UPDATE fact_events SET l1_retrieval_scope=? WHERE source='settings_profile'",
                   (int(L1RetrievalScope.FACT_AUTHORITATIVE),))
    audit = await memory.l1.get_user_visible_event(ref)
    assert audit["l1_retrieval_scope"] == "fact_authoritative"
    service = HybridRetrievalService(memory, config=RetrievalConfig(intent_decider_llm_enabled=False))
    request = RetrievalQuery(query="codename", query_mode=mode, user_id="u1", include_conversation=True)
    result = await service.query(request)
    assert "old-name" in {row["event_id"] for row in result.l1_events}
    assert all(row["source"] != "settings_profile" for row in result.l1_events)
    # Application surfaces can project an already assembled payload or reopen a reference.
    assert not project_historical_recall(payload=RetrievalPayload(l1_events=[audit]), request=request).findings
    assert not (await service.query(RetrievalQuery(
        query="", user_id="u1", query_mode=mode, read_event_id=ref,
    ))).l1_events
    assert not recall_event_filter(request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)(audit)
    assert not await govern_summary_evidence(
        memory, [{"source_event_ids": ["old-name", ref]}], request, USER_VISIBLE_L1_RETRIEVAL_SCOPES,
    )

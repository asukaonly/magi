"""G01/G02/G04/G06/X01/X03. Same name, different evidence, recipients and lifetimes."""
from __future__ import annotations

from dataclasses import replace
import json

import pytest

from magi.config import get_config
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.history_imports.import_content import _memory_event_for_record
from magi.memory.history_imports.models import HistoryImportRecord
from magi.memory.hybrid_retrieval.models import RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.personal_history import PersonalHistory
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.tool_context_historical import pack_historical_recall
from magi.memory.statements import (
    ReportedSubject, VisibleMessage, partition_statements, private_statement, thread_scope, visible_thread_input,
)
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use, model_lookup

from .test_durable_forgetting import _build_memory

OWNER = str(CANONICAL_LOCAL_USER)
THREAD = thread_scope("channel:work", "friday")
DAY = 86400


def use_private():
    return UseContext.capture(
        owner_id=OWNER, sender_ref=OWNER, persona_id="q", purpose="chat",
        visibility_scope=OWNER_PRIVATE, explicit_lookup=True,
    )


def use_visible():
    return UseContext.capture(owner_id=OWNER, sender_ref="member:verified", persona_id=None,
                              purpose="thread", visibility_scope=THREAD, audience=THREAD)


def imported(key="a", speaker="provider-user-101", *, source="dinner", role="other"):
    return _memory_event_for_record(HistoryImportRecord(
        job_record_id=key, job_id="file", source_record_key=key, file_fingerprint="file",
        source_id=source, source_name=source, source_kind="chat", parsed_session_key=source,
        session_id=f"import-{source}", session_seq=1, speaker_id=speaker, speaker_name="小周",
        content="我这周不吃辣，周五吃清淡点吧。", message_key=key, parent_message_key=None,
        event_at=1_720_000_000.0, timestamp_confidence="exact", timestamp_anchor_source="record",
        calendar_timezone_id="Asia/Shanghai", meaningful=True, event_id=key, source_role=role, speaker_role=role,
    ))


def test_partition_by_author_and_subject_preserves_ignorance():
    owner = use_private()
    message = dict(user_id=OWNER, event_id="me", author_type="user", source="chat",
                   content="小周这周不吃辣。", confidential_hint=True)
    reported = private_statement(message, owner_id=OWNER, subject=ReportedSubject("person:x", 0, DAY))
    assert reported.epistemic_basis == "reported" and reported.key.author_ref == "owner"
    assert reported.applies_at(0) and not reported.applies_at(DAY)
    unknown = private_statement(message, owner_id=OWNER)
    assert unknown.key.subject_ref is None and not unknown.applies_at(0)
    assert len(partition_statements([reported, reported], owner)[reported.key]) == 1
    assert not partition_statements([reported], use_visible())
    assert not private_statement({**message, "visibility_scope": THREAD}, owner_id=OWNER)
    assert not private_statement({**message, "metadata_json": json.dumps({"visibility_scope": THREAD})}, owner_id=OWNER)
    assert not private_statement({**message, "metadata_json": {"source_connection_id": "fake"}}, owner_id=OWNER)
    assert not private_statement({**message, "user_id": "other"}, owner_id=OWNER)


def test_visible_thread_semantic_differential_and_no_fallback(monkeypatch):
    use = use_visible()
    dinner = VisibleMessage(OWNER, THREAD, "one", "zhou", 1, "我这周不吃辣",
                            subject_id="zhou", valid_from=0, valid_to=7 * DAY)
    report = replace(dinner, message_id="two", timestamp=2, sender_id="wang", content="小周说清淡点")
    lunch = replace(dinner, message_id="three", timestamp=3, sender_id="host", content="周五七点粥店",
                    subject_id=None, valid_from=None, valid_to=None)
    public = [dinner, report, lunch]
    expected = visible_thread_input(use, public, as_of=2 * DAY)
    assert [item["basis"] for item in expected] == ["self_report", "reported", "utterance"]
    assert expected[1]["subject_ref"] == expected[0]["author_ref"] != expected[1]["author_ref"]
    assert expected[0]["applies_now"] and not expected[2]["applies_now"]
    assert not any(item["applies_now"] for item in visible_thread_input(use, public, as_of=14 * DAY))
    for cause in ("小周胃疼，建议附近安静的地方", "要陪客户，订全城最贵的餐厅", "只要川菜", "没有别的原因"):
        restricted = [
            replace(dinner, scope=OWNER_PRIVATE, content=cause, replaces="one"),
            replace(dinner, confidential_hint=True, content=cause, replaces="one"),
            replace(dinner, scope=thread_scope("channel:other", "friday"), content=cause),
            replace(dinner, owner_id="not-me", content=cause),
        ] * 50
        assert visible_thread_input(use, restricted + public + restricted, as_of=DAY) == expected
        assert visible_thread_input(use, public + restricted, as_of=DAY, limit=1) == expected[-1:]
    assert visible_thread_input(use, public + [replace(dinner, withdrawn=True)], as_of=DAY) == expected[1:]
    assert visible_thread_input(use, public + [replace(dinner, content="ambiguous")], as_of=DAY) == expected[1:]
    correction = replace(dinner, message_id="four", replaces="one", timestamp=4, content="我可以吃辣了")
    assert visible_thread_input(use, public + [correction], as_of=DAY)[0] == expected[1]
    assert visible_thread_input(use, public + [replace(correction, withdrawn=True)], as_of=DAY) == expected[1:]
    assert not visible_thread_input(use_private(), public, as_of=DAY)
    assert not visible_thread_input(replace(use, audience="other"), public, as_of=DAY)
    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "chat_association")
    assert not visible_thread_input(use, public, as_of=DAY)


@pytest.mark.asyncio
async def test_imported_speakers_are_scoped_and_withdrawal_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(get_config().agent.memory, "external_memory_use", "query_only")
    use = use_private()
    refs = [imported(), imported("b", source="office"), imported("c", speaker="not-the-same", source="other"),
            imported("d", speaker="", source="no-id"), imported("e", source="mine", role="user"),
            imported("f", source="bot", role="assistant")]
    assert [r.cognition_eligible for r in refs] == [False, False, False, False, True, False]
    request = RetrievalQuery(query="那次谁说的", user_id=OWNER, read_event_id="a", query_mode="episode_recall",
                             include_conversation=True, is_local_llm=True)
    for phase in ("initial", "restart"):
        memory = _build_memory(tmp_path)
        await memory.initialize(start_workers=False)
        try:
            service = HybridRetrievalService(memory)
            if phase == "initial":
                for event in refs:
                    await memory.l1.store(event)
            history = PersonalHistory(memory, user_id=OWNER, client_id="local-owner")
            with bind_use(use):
                assert not (await service.query(request)).l1_events
                async with model_lookup(OWNER):
                    if phase == "restart":
                        assert not (await service.query(request)).l1_events
                        assert not await history.originals(["a"])
                    else:
                        labels = []
                        for event in refs:
                            req = replace(request, read_event_id=event.event_id)
                            payload = await service.query(req)
                            recall = project_historical_recall(payload=payload, request=req)
                            finding, = recall.findings
                            labels.append(finding["attribution"])
                            assert finding["statement"] == event.content
                            assert finding["evidence_semantics"] == "historical_record"
                            assert event.source_item_id != labels[-1]["author_ref"]
                            assert "provider-user-101" not in str(labels)
                        assert [label["role"] for label in labels] == [
                            "other", "other", "other", "unknown", "owner", "assistant",
                        ]
                        assert len({item["author_ref"] for item in labels}) == len(labels)
                        assert all(label["speaker"] == "小周" for label in labels[:3])
                        assert all("subject_ref" not in label for label in labels)
                        search = replace(
                            request, query="谁说这周不吃辣", read_event_id=None,
                            source_filters=["history_import"], limit=12,
                        )
                        found = await service.query(search)
                        findings = project_historical_recall(payload=found, request=search).findings
                        speakers = {item.get("attribution", {}).get("author_ref") for item in findings}
                        assert {labels[0]["author_ref"], labels[1]["author_ref"]} <= speakers, (found, findings)
                        text, selected = pack_historical_recall(
                            {"status": "found", "findings": findings}, max_items=12, max_text_chars=250,
                            max_encoded_chars=24000,
                        )
                        assert "provider-user-101" not in text
                        assert "小周" in text and "third-party statements" in text
                        assert labels[0]["author_ref"] in text and labels[1]["author_ref"] in text
                        assert len(selected["findings"]) >= 2
                        assert await memory.forget_source_event("a")
                        assert not (await service.query(request)).l1_events
                    assert (await service.query(replace(request, read_event_id="b"))).l1_events
            with bind_use(use_visible()):
                assert not (await service.query(replace(request, read_event_id="b"))).l1_events
                assert not await history.originals(["b"])
                with pytest.raises(PermissionError):
                    async with model_lookup(OWNER):
                        pytest.fail("Thread cannot upgrade to owner")
        finally:
            await memory.shutdown()


@pytest.mark.asyncio
async def test_other_person_facts_require_all_reporter_evidence(tmp_path):
    from magi.memory.hybrid_retrieval.models import RetrievalPayload
    from magi.memory.hybrid_retrieval.statement_governance import govern_reported_claims
    from .test_durable_forgetting import _event

    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        await memory.l1.store(replace(_event("said", content="小周爱听爵士"), user_id=OWNER))
        await memory.l1.store(imported())
        edge = dict(subject_id="person:zhou", subject="小周", object="爵士", object_id="topic:jazz",
                    predicate="LIKES", evidence_event_ids=["said"])
        correction = {**edge, "evidence_event_ids": [], "_governed_valid_at": 10, "extraction_method": "explicit",
                      "source_type": "user_correction", "evidence_class": "user_self_report", "authority_ref": "correction:x"}
        own = {**edge, "subject_id": "user:" + OWNER, "subject": "我"}
        payload = RetrievalPayload(l2_relationships=[
            edge, {**edge, "evidence_event_ids": ["said", "a"]},
            {**edge, "evidence_event_ids": ["said", "gone"]}, correction, own,
        ])
        req = RetrievalQuery(user_id=OWNER, query="小周喜欢什么", is_local_llm=True)
        with bind_use(use_private()):
            async with model_lookup(OWNER):
                await govern_reported_claims(memory, payload, req)
                assert len(payload.l2_relationships) == 3
                assert payload.l2_relationships[-1] == own
                first, second = payload.l2_relationships[:2]
                assert first["statement_attribution"]["basis"] == "reported"
                assert first["statement_attribution"] == second["statement_attribution"]
                assert await memory.forget_source_event("said")
                await govern_reported_claims(memory, payload, req)
                assert payload.l2_relationships == [second, own]
    finally:
        await memory.shutdown()

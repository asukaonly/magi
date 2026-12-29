"""Only attributable, currently visible introductions may resolve an ordinary chat nickname."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.core.sqlite import sqlite_connection_async
from magi.memory.hybrid_retrieval.models import RetrievalQuery
from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.person_references import resolve_person_references


async def test_shared_nickname_keeps_separate_sources_and_obeys_governance(
    tmp_path, ensure_db_schema, monkeypatch
):
    path = str(tmp_path / "memory.db")
    ensure_db_schema("memory_shared", path)
    catalog = L2EntityCatalog(db_path=path, vector_enabled=False)
    events = {}
    blocked = set()
    l1 = SimpleNamespace(
        fetch_events=AsyncMock(side_effect=lambda ids: [events[key] for key in ids])
    )
    memory = SimpleNamespace(
        l2_entity_catalog=catalog,
        l1=l1,
        l2=SimpleNamespace(
            db_path=path,
            active_correction_evidence_event_ids=AsyncMock(
                side_effect=lambda ids: blocked.intersection(ids)
            ),
        ),
        memory_operation_guard=nullcontext,
        memory_clear_in_progress=lambda: False,
    )
    monkeypatch.setattr("magi.memory.person_references.is_active_chat_llm_local", lambda: False)

    async def introduce(key, name, nickname, content, **overrides):
        events[key] = {
            "event_id": key,
            "user_id": "me",
            "source": "chat",
            "event_type": "UserMessage",
            "l1_retrieval_scope": "fact_authoritative",
            "evidence_class": "user_self_report",
            "content": content,
            **overrides,
        }
        await catalog.upsert_entity(
            entity_id=name, canonical_name=name, entity_type="person", source_event_ids=[key]
        )
        await catalog.add_alias(entity_id=name, alias_text=nickname, source_event_ids=[key])

    async def matches():
        return await resolve_person_references(memory, RetrievalQuery(query="Chris called.", user_id="me"))

    await introduce(
        "work", "Ada", "Chris", "I call my coworker Ada Chris.\n> Secret quoted passage."
    )
    await introduce("other", "Vera", "Chris", "I call Vera Chris.", user_id="another-user")
    await introduce(
        "private",
        "Alice",
        "Chris",
        "I call Alice Chris.",
        metadata_json={"privacy_level": "private"},
    )
    await introduce("deleted", "Nina", "Chris", "I call Nina Chris.", deleted_at=3)
    await introduce("quoted", "Bella", "Chris", "> I call Bella Chris.")
    await introduce("incorrect", "Jane", "Chris", "I call Jane Chris.")
    blocked.add("incorrect")

    (single,) = await matches()
    assert single["candidates"] == [
        {
            "entity_id": "Ada",
            "canonical_name": "Ada",
            "evidence": [{"event_id": "work", "content": "I call my coworker Ada Chris."}],
        }
    ]
    assert await resolve_person_references(memory, RetrievalQuery(query="Christopher called.", user_id="me")) == []

    await introduce("home", "Rose", "chris", "I call my neighbor Rose chris.")
    from magi.context.retrieval import ContextRetrievalService

    prompt = await ContextRetrievalService(memory).build_retrieved_memory_payload(
        user_id="me", session_id="s", query="Chris called.", task_category="general",
        context_text="Chris called.", include_person_references=True,
    )
    await prompt["verify_retrieved_context"]()

    from magi.memory.person_references import check_person_references
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    use = UseContext.capture(owner_id="me", sender_ref="me", persona_id=None, purpose="lookup",
                             visibility_scope=OWNER_PRIVATE)
    events["work"]["timestamp"], events["home"]["timestamp"] = 100, 200
    query = RetrievalQuery(query="Ada's tag", exclude_user_text="What's the tag for Chris?",
                           user_id="me", for_finding_projection=True)
    with bind_use(use):
        assert (await check_person_references(memory, query, "exact_fact")).ambiguous_introductions == {"work", "home"}
        assert not (await check_person_references(memory, query, "history")).ambiguous_introductions
        query.time_range = {"start": 150}
        assert not (await check_person_references(memory, query, "exact_fact")).ambiguous_introductions
        query.time_range = {}
        query.session_id = "unrelated"
        assert not (await check_person_references(memory, query, "exact_fact")).ambiguous_introductions
        query.session_id = None
        query.domain_filters = ["external_activity"]
        assert not (await check_person_references(memory, query, "exact_fact")).ambiguous_introductions
        query.domain_filters = []
        query.source_filters = ["mail"]
        assert not (await check_person_references(memory, query, "exact_fact")).ambiguous_introductions
        query.source_filters = []
    (shared,) = await matches()
    assert {
        person["canonical_name"]: person["evidence"][0]["event_id"]
        for person in shared["candidates"]
    } == {
        "Ada": "work",
        "Rose": "home",
    }

    async with sqlite_connection_async(path) as db:
        await db.execute(
            "INSERT INTO memory_source_event_tombstones(event_id, reason, created_at) VALUES ('work', 'forgotten', 2)"
        )
        await db.commit()
    (remaining,) = await matches()
    with pytest.raises(RuntimeError):
        await prompt["verify_retrieved_context"]()
    with bind_use(use):
        assert not (await check_person_references(memory, query, "current_state")).ambiguous_introductions
    assert [person["canonical_name"] for person in remaining["candidates"]] == ["Rose"]

    memory.l2.active_correction_evidence_event_ids.side_effect = OSError("unavailable")
    assert await matches() == []
    with bind_use(use):
        assert not (await check_person_references(memory, query, "current_state")).complete


@pytest.mark.parametrize(("question", "unresolved"), [
    ("林晴的资料袋标签是什么", True),
    ("运营组林晴的资料袋标签是什么", False),
    ("设计组林晴和运营组林晴分别是谁", False),
    ("设计组林晴和林晴是同事吗", True),
    ("Chris called", True),
    ("Christopher called", False),
    ("Ada Chris called", False),
    ("Ada Chris called Chris", True),
])
def test_explicit_qualification_must_cover_each_shared_name(question, unresolved):
    from magi.memory.person_references import unqualified_homonyms

    def group(surface, names):
        return {"surface": surface, "candidates": [
            {"canonical_name": name, "entity_id": str(i)} for i, name in enumerate(names)
        ]}

    assert bool(list(unqualified_homonyms(question, [
        group("林晴", ["运营组林晴", "设计组林晴"]), group("Chris", ["Ada Chris", "Rose Chris"]),
    ]))) is unresolved
    assert not list(unqualified_homonyms(question, [group("林晴", ["设计组林晴"])]))


def test_two_people_with_same_full_name_are_not_a_qualifier():
    from magi.memory.person_references import unqualified_homonyms

    people = [{"canonical_name": "Lou Li", "entity_id": str(i)} for i in range(2)]
    group = {"surface": "Li", "candidates": people}
    assert list(unqualified_homonyms("Lou Li", [group])) == [group]

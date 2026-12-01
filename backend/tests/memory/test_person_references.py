"""Only attributable, currently visible introductions may resolve an ordinary chat nickname."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

from magi.core.sqlite import sqlite_connection_async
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
        return await resolve_person_references(memory, text="Chris called.", user_id="me")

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
    assert await resolve_person_references(memory, text="Christopher called.", user_id="me") == []

    await introduce("home", "Rose", "chris", "I call my neighbor Rose chris.")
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
    assert [person["canonical_name"] for person in remaining["candidates"]] == ["Rose"]

    memory.l2.active_correction_evidence_event_ids.side_effect = OSError("unavailable")
    assert await matches() == []

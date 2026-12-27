"""Reflection input obeys memory ownership, correction and forgetting rules."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from magi.config.memory_models import PrivacyFilterSettings
from magi.core.sqlite import sqlite_connection_async
from magi.memory.reflection_evidence import ReflectionEvidenceReader


async def test_evidence_reader_excludes_other_users_and_governed_records(tmp_path, ensure_db_schema):
    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    base = dict(user_id="u1", cognition_eligible=True, content="A source", deleted_at=None,
                memory_domain="user_authored", source="chat", timestamp=1, author_type="user")
    events = [dict(base, event_id="ok"), dict(base, event_id="other", user_id="u2"),
              dict(base, event_id="disabled", cognition_eligible=False),
              dict(base, event_id="deleted", deleted_at=2),
              dict(base, event_id="trace", memory_domain="runtime_telemetry")]
    l1 = SimpleNamespace(query_events=AsyncMock(return_value=events),
                         get_user_visible_event=AsyncMock(side_effect=lambda identity: next((e for e in events if e["event_id"] == identity), None)))
    reader = ReflectionEvidenceReader(SimpleNamespace(l1=l1, memory_db_path=str(path)))
    assert [row["event_id"] for row in await reader.recent("u1")] == ["ok"]
    assert await reader.current("u1", ["other", "disabled", "deleted"]) == []
    revision = await reader.governance_revision()
    async with sqlite_connection_async(path) as db:
        await db.execute("INSERT INTO memory_subject_revisions VALUES ('subject',1,1)")
        await db.commit()
    assert await reader.governance_revision() != revision


async def test_watch_scan_uses_capture_cursor_and_governed_reads(tmp_path, ensure_db_schema):
    memory_path = tmp_path / "memory.db"
    l1_path = tmp_path / "l1.db"
    ensure_db_schema("memory_shared", memory_path)
    async with sqlite_connection_async(l1_path) as db:
        await db.execute("CREATE TABLE fact_events(event_id TEXT,user_id TEXT,source TEXT,created_at REAL,deleted_at REAL,cognition_eligible INTEGER)")
        await db.executemany("INSERT INTO fact_events VALUES (?,'u1','notes',2,NULL,1)", [(f"e{index:02}",) for index in range(26)])
        await db.execute("INSERT INTO fact_events VALUES ('other','u2','private',3,NULL,1)")
        await db.commit()
    events = {f"e{index:02}": dict(event_id=f"e{index:02}", user_id="u1", source="notes", author_type="user", content="Late imported material", timestamp=0,
                                  cognition_eligible=index != 0, memory_domain="user_authored", deleted_at=None) for index in range(26)}
    events["e17"]["metadata_json"] = {"exclude_from_llm": True}
    l1 = SimpleNamespace(get_user_visible_event=AsyncMock(side_effect=lambda key: events.get(key)))
    reader = ReflectionEvidenceReader(SimpleNamespace(l1=l1, l1_db_path=str(l1_path), memory_db_path=str(memory_path)))
    assert await reader.watch_sources("u1") == ["notes"]
    first, cursor, last = await reader.watch_changes("u1", ["notes"], 1, "")
    assert len(first) == 22 and last == "e23"
    assert "e17" not in {item["event_id"] for item in first}
    second, cursor, last = await reader.watch_changes("u1", ["notes"], cursor, last)
    assert [row["event_id"] for row in second] == ["e24", "e25"]
    assert await reader.watch_changes("u1", ["notes"], cursor, last) == ([], cursor, last)


async def test_background_generation_and_reuse_check_current_egress_rules(tmp_path, ensure_db_schema, monkeypatch):
    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    base = dict(user_id="u1", cognition_eligible=True, content="An ordinary title", deleted_at=None,
                memory_domain="external_activity", source="browser", timestamp=1, author_type="user")
    events = {
        "public": dict(base, event_id="public"),
        "restricted": dict(base, event_id="restricted", metadata_json={"exclude_from_llm": True}),
        "rule": dict(base, event_id="rule", metadata_json={"url": "https://private.example.org/doc"}),
    }
    l1 = SimpleNamespace(query_events=AsyncMock(return_value=list(events.values())),
                         get_user_visible_event=AsyncMock(side_effect=lambda key: events.get(key)))
    policy = PrivacyFilterSettings(enabled=False, blocked_domain_patterns=["private.example.org"])
    monkeypatch.setattr("magi.memory.model_egress.resolve_privacy_filter_settings", lambda: policy)
    reader = ReflectionEvidenceReader(SimpleNamespace(l1=l1, memory_db_path=str(path)))
    assert [event["event_id"] for event in await reader.recent("u1")] == ["public", "rule"]
    policy.enabled = True
    assert [event["event_id"] for event in await reader.current("u1", list(events))] == ["public"]
    assert [event["event_id"] for event in await reader.recent("u1")] == ["public"]


async def test_journal_checks_scoped_ledger_instead_of_ordinary_subject_updates(tmp_path, ensure_db_schema):
    from magi.memory.l2.corrections.models import CorrectionKind, CorrectionTargetKind, NewMemoryCorrection
    from magi.memory.l2.corrections.repository import MemoryCorrectionRepository
    from magi.memory.reflection_evidence import JournalEvidenceReader

    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    base = dict(user_id="u", source="chat", event_type="USER_MESSAGE", cognition_eligible=True,
                content="A user statement", timestamp=12, memory_domain="user_authored", author_type="user",
                l1_retrieval_scope="fact_authoritative")
    rows = [dict(base, event_id=key, turn_id=f"turn-{key}") for key in ("a", "b", "c")]
    l1 = SimpleNamespace(query_events=AsyncMock(return_value=rows), fetch_events=AsyncMock(return_value=rows))
    journal = JournalEvidenceReader(SimpleNamespace(l1=l1, memory_db_path=str(path)))
    ids = ["a", "b", "c"]
    initial = await journal.governance_revision()
    async with sqlite_connection_async(path) as db:
        await db.execute("INSERT INTO memory_subject_revisions VALUES ('unrelated', 1, 12)")
        await db.commit()
    assert await journal.governance_revision() == initial
    repository = MemoryCorrectionRepository(str(path))

    async def correct(key, events):
        await repository.create(NewMemoryCorrection(
            correction_id=key, request_id=key, actor_id="u", target_kind=CorrectionTargetKind.ASSERTION,
            target_id=key, slot_key="interest", claim_fingerprint=key, correction_kind=CorrectionKind.RECORD_ERROR,
            before={"evidence_events": events}, request_fingerprint=key, created_at=13,
        ), subject_keys=["subject"])

    await correct("scoped", ["b"])
    assert await journal.governance_revision() == initial
    assert [r["event_id"] for r in await journal.current("u", ids)] == ["a", "c"]
    async with sqlite_connection_async(path) as db:
        await db.execute("INSERT INTO memory_source_event_tombstones VALUES ('turn-a','removed',14)")
        await db.commit()
    assert [r["event_id"] for r in await journal.recent("u")] == ["c"]
    await correct("unknown", "malformed")
    assert await journal.governance_revision() != initial
    assert not await journal.current("u", ids)
    assert not await journal.recent("u")


async def test_journal_identity_and_clear_fences_are_durable(tmp_path, ensure_db_schema):
    from magi.memory.reflection_evidence import JournalEvidenceReader

    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    journal = JournalEvidenceReader(SimpleNamespace(memory_db_path=str(path)))
    initial = await journal.governance_revision()
    async with sqlite_connection_async(path) as db:
        await db.execute("""INSERT INTO entity_identity_operations VALUES
            ('identity', 'request', 'hash', 'merge', 'old', 'new', 'person', 'person', 'u', '{}', 23)""")
        await db.commit()
    merged = await journal.governance_revision()
    assert merged != initial
    async with sqlite_connection_async(path) as db:
        await db.execute("UPDATE memory_clear_state SET generation = generation + 1")
        await db.commit()
    assert await journal.governance_revision() != merged


async def test_relationship_confirmations_require_owned_user_source_not_just_reply(tmp_path, ensure_db_schema):
    from magi.memory.reflection_evidence import JournalEvidenceReader
    from magi.memory.source_event_governance import chat_session_source_reference

    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    base = dict(user_id="u", source="chat", event_type="USER_MESSAGE", cognition_eligible=True,
                content="Only when I ask.", timestamp=10, memory_domain="user_authored",
                l1_retrieval_scope="fact_authoritative", session_id="s", turn_id="t")
    rows = [dict(base, event_id="user-event", source_item_id="u-msg", author_type="user"),
            dict(base, event_id="reply-event", source_item_id="reply", author_type="assistant")]
    l1 = SimpleNamespace(list_active_event_ids_by_chat_sources=AsyncMock(return_value=["user-event", "reply-event"]),
                         fetch_events=AsyncMock(return_value=rows))
    journal = JournalEvidenceReader(SimpleNamespace(l1=l1, memory_db_path=str(path)))
    ref = chat_session_source_reference(user_id="u", session_id="s")
    group = ("t", ref, "reply")
    candidates = {group, ("t", ref, "another"), ("t", "wrong-session", "reply")}
    assert (await journal.user_confirmations("u", candidates)).keys() == {group}
    async with sqlite_connection_async(path) as db:
        await db.execute("INSERT INTO memory_source_event_tombstones VALUES ('user-event','removed',15)")
        await db.commit()
    assert not await journal.user_confirmations("u", candidates)


async def test_journal_charges_only_governed_participants_to_the_input_limit(tmp_path, ensure_db_schema):
    from magi.memory.reflection_evidence import JournalEvidenceReader

    path = tmp_path / "memory.db"
    ensure_db_schema("memory_shared", path)
    base = dict(user_id="u", source="chat", event_type="USER_MESSAGE", cognition_eligible=True,
                content="A visible message", timestamp=12, memory_domain="user_authored", author_type="user",
                l1_retrieval_scope="fact_authoritative", session_id="s")
    rows = [dict(base, event_id=str(i), turn_id=f"turn-{i}") for i in range(260)]
    rows[60]["metadata_json"] = {"visibility_scope": "another_thread"}
    rows[61]["metadata_json"] = {"history_import": True}
    rows[62]["metadata_json"] = {"source_connection_id": "import"}
    rows[63]["metadata_json"] = {"owner_id": "someone_else"}
    rows[64]["author_type"] = "other"
    rows[65]["memory_domain"] = "external_activity"
    rows[66] = rows[59]
    rows[67]["cognition_eligible"] = False
    rows[68].update(cognition_eligible=False, memory_domain="interaction",
                    metadata_json={"reply_feedback_scope": "relationship"})

    async def query(**kw):
        assert kw["source_filters"] == ["chat"] and kw["user_id"] == "u"
        assert kw.get("cognition_eligible") is None and not kw["include_embedding_fields"]
        return rows[kw["offset"]:kw["offset"] + kw["limit"]]

    l1 = SimpleNamespace(query_events=AsyncMock(side_effect=query))
    journal = JournalEvidenceReader(SimpleNamespace(l1=l1, memory_db_path=str(path)))
    admit = AsyncMock(side_effect=lambda row: int(row["event_id"]) >= 60)
    selected = await journal.recent("u", limit=2, admit=admit)
    assert [row["event_id"] for row in selected] == ["69", "70"]
    assert l1.query_events.await_count == 2 and admit.await_count == 62
    l1.query_events.reset_mock()
    assert not await journal.recent("u", limit=2, admit=AsyncMock(return_value=False))
    assert l1.query_events.await_count == 4

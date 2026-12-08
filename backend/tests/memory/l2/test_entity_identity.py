"""Entity identity must survive replay without merging unrelated names."""

import pytest

from magi.memory.l2.entities.catalog import L2EntityCatalog
from magi.memory.l2.entities.identity import scoped_entity_id, normalized_entity_name


@pytest.mark.asyncio
async def test_unicode_names_with_the_same_ascii_suffix_remain_separate(tmp_path):
    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    names = ["动态 (2)", "垃圾邮件 (2)", "星际争霸2", "流浪地球2"]
    ids = [scoped_entity_id("media", "source", normalized_entity_name(n)) for n in names]
    assert len(set(ids)) == len(names)
    for _ in range(2):
        for name, entity_id in zip(names, ids):
            await catalog.upsert_entity(
                entity_id=entity_id, entity_type="media", canonical_name=name
            )
    rows = await catalog.list_entities(limit=10)
    assert {r["canonical_name"] for r in rows} == set(names)
    assert len(rows) == 4


@pytest.mark.asyncio
async def test_name_change_requires_explicit_identity_authority(tmp_path):
    catalog = L2EntityCatalog(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    entity_id = scoped_entity_id("media", "source", "game-42")
    await catalog.upsert_entity(
        entity_id=entity_id, entity_type="media", canonical_name="星际争霸2"
    )
    with pytest.raises(ValueError, match="different canonical name"):
        await catalog.upsert_entity(
            entity_id=entity_id, entity_type="media", canonical_name="流浪地球2"
        )
    await catalog.upsert_entity(
        entity_id=entity_id, entity_type="media", canonical_name="StarCraft II", allow_rename=True
    )
    rows = await catalog.list_entities(limit=10)
    assert [(r["entity_id"], r["canonical_name"]) for r in rows] == [(entity_id, "StarCraft II")]


@pytest.mark.asyncio
async def test_namespaced_source_keys_and_homonyms_are_distinct(tmp_path):
    from magi.memory.l2.entities.identity import entity_hint_id
    from magi.memory.l2.pipeline import L2Pipeline
    from magi.memory.l2.entities.catalog import L2EntityCatalog

    hint = {"mention_text": "张伟", "entity_type": "person", "source_entity_key": "42"}
    a = entity_hint_id(hint, source="contacts", event_id="one")
    assert a == entity_hint_id(hint, source="contacts", event_id="two")
    b = entity_hint_id(hint, source="calendar", event_id="one")
    c = entity_hint_id({**hint, "source_entity_key": "43"}, source="contacts", event_id="one")
    assert len({a, b, c}) == 3
    catalog = L2EntityCatalog(db_path=str(tmp_path / "entities.db"))
    for identity in (a, b, c):
        await catalog.upsert_entity(entity_id=identity, canonical_name="张伟", entity_type="person")
    pipeline = L2Pipeline(None)
    pipeline.state.entity_catalog = catalog
    index = await pipeline.entity_evidence.build_catalog_name_index()
    assert "张伟" not in index
    assert index[a] == a
    assert (await catalog.resolve_alias("张伟", entity_type="person"))["decision"] != "match"


@pytest.mark.asyncio
async def test_unresolved_homonyms_do_not_share_identity_or_replay_count(tmp_path):
    from magi.memory.l2.pipeline import L2Pipeline
    from magi.memory.l2.entities.catalog import L2EntityCatalog

    pipeline = L2Pipeline(None)
    pipeline.state.entity_catalog = L2EntityCatalog(db_path=str(tmp_path / "entities.db"))
    args = dict(entity_type="person", mention_text="王伟", mention_confidence=0.95)
    first = await pipeline.entity_ids.finalize_unresolved_entity(
        **args, mention={"allocation_key": "decision1"}, source_event_ids=["event1"]
    )
    second = await pipeline.entity_ids.finalize_unresolved_entity(
        **args, mention={"allocation_key": "decision2"}, source_event_ids=["event2"]
    )
    # A host operation identity survives a restart without using names as keys.
    pipeline.state.entity_catalog = L2EntityCatalog(db_path=str(tmp_path / "entities.db"))
    replay = await pipeline.entity_ids.finalize_unresolved_entity(
        **args, mention={"allocation_key": "decision1"}, source_event_ids=["event1"]
    )
    assert first == replay
    assert first[0] != second[0]
    assert len(await pipeline.state.entity_catalog.list_entities()) == 2


@pytest.mark.asyncio
async def test_grounding_names_follow_external_catalog_changes_and_restore(tmp_path):
    import sqlite3

    path = tmp_path / "memory.db"
    catalog = L2EntityCatalog(db_path=str(path), vector_enabled=False)
    for entity_id in ("a", "b"):
        await catalog.upsert_entity(entity_id=entity_id, canonical_name=entity_id, entity_type="media")
    baseline = await catalog.get_name_index()
    with sqlite3.connect(path) as db:
        db.execute("UPDATE entity_catalog SET updated_at=updated_at+1")
        assert await catalog.get_name_index() is baseline
        db.execute("UPDATE entity_catalog SET canonical_name='Straße' WHERE entity_id='a'")
        db.commit()
        assert (await catalog.get_name_index())["strasse"] == "a"
        db.execute("""
            INSERT INTO entity_aliases(entity_id, alias_text, normalized_alias, created_at, updated_at)
            VALUES ('b', 'STRASSE', 'strasse', 0, 0)
        """)
        db.commit()
        assert "strasse" not in await catalog.get_name_index()
        with sqlite3.connect(tmp_path / "backup.db") as backup:
            db.backup(backup)
            db.execute("DELETE FROM entity_aliases")
            db.execute("DELETE FROM entity_catalog WHERE entity_id='b'")
            db.commit()
            assert await catalog.get_name_index() == {"a": "a", "strasse": "a"}
            backup.backup(db)
        assert await catalog.get_name_index() == {"a": "a", "b": "b"}

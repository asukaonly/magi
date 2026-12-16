"""Relationship changes fence direct discovery without discarding text indexes."""

import sqlite3

from alembic import command

from magi.db.runner import _build_config, get_migration_target
from magi.memory.l1.storage.events import SqliteMemoryEventRepository
from magi.memory.l2.experiences.organization import OrganizationStore


async def test_entity_clock_covers_both_namespaces_and_rollback(tmp_path):
    path = tmp_path / "l1.db"
    config = _build_config(get_migration_target("l1"), path)
    command.upgrade(config, "head")
    reader = SqliteMemoryEventRepository(str(path)).local_history
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO l1_event_entities VALUES ('a','x',NULL,NULL,1)")
        db.rollback()
        assert await reader.history_relation_revision() == 0
        db.execute("INSERT INTO l1_event_entities VALUES ('a','x',NULL,NULL,1)")
        db.execute("INSERT INTO l1_event_entity_projection_state VALUES ('b',1,'token',1,'fp',1)")
        db.execute("INSERT INTO l1_projected_event_entities VALUES ('b','x',NULL,NULL,1,'token',1,1)")
        db.commit()
        assert await reader.history_relation_revision() == 2
        db.execute("UPDATE l1_event_entities SET entity_id='y'")
        db.execute("DELETE FROM l1_projected_event_entities")
        db.commit()
        assert await reader.history_relation_revision() == 4
        assert await reader.history_revisions() == (1, 0)
    command.downgrade(config, "v10_history_segments")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT entity_id FROM l1_event_entities").fetchone() == ("y",)


async def test_episode_clock_ignores_summary_edits_and_includes_dependencies(tmp_path):
    path = tmp_path / "memory.db"
    config = _build_config(get_migration_target("memory_shared"), path)
    command.upgrade(config, "head")
    reader = OrganizationStore(str(path), "owner")
    assert await reader.history_relation_revision() == 0
    with sqlite3.connect(path) as db:
        db.execute("""INSERT INTO episodes(episode_id,time_start,time_end,created_at,updated_at)
                      VALUES('walk',1,2,1,2)""")
        db.execute("INSERT INTO episode_events(episode_id,event_id,added_at) VALUES('walk','a',1)")
        db.execute("UPDATE episodes SET summary='local'")
        db.commit()
        assert await reader.history_relation_revision() == 2
        db.execute("UPDATE episodes SET status='active'")
        db.execute("UPDATE episode_events SET membership_role='excluded'")
        db.execute("INSERT INTO experience_dependencies VALUES ('story','title','b')")
        db.commit()
        assert await reader.history_relation_revision() == 5
        assert db.execute("SELECT revision FROM history_visibility").fetchone() == (0,)
    command.downgrade(config, "v73_search_visibility")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT status FROM episodes").fetchone() == ("active",)

"""Cross-provider facet searches need a field-first index even without source IDs."""

import sqlite3

from alembic import command

from magi.db.runner import _build_config, get_migration_target


def test_source_facet_lookup_supports_new_providers_and_preserves_existing_rows(tmp_path):
    path = tmp_path / "l1.db"
    config = _build_config(get_migration_target("l1"), path)
    command.upgrade(config, "v8_owner_history_index")
    with sqlite3.connect(path) as db:
        db.execute("""INSERT INTO fact_events (
            event_id,user_id,timestamp,created_at,event_type,source,memory_domain,author_type,content_type,content
        ) VALUES ('a','owner',0,0,'visit','new_reader',1,1,1,'hello')""")
        db.execute("""INSERT INTO l1_source_facets(event_id,source,facet_name,normalized_text_value)
            VALUES ('a','new_reader','browser.domain','example org')""")
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        query = "SELECT event_id FROM l1_source_facets WHERE facet_name=? AND normalized_text_value=?"
        params = ("browser.domain", "example org")
        plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query, params)]
        assert any("SEARCH" in step and "idx_l1_facet_lookup" in step for step in plan)
        assert db.execute(query, params).fetchall() == [("a",)]
    command.downgrade(config, "v8_owner_history_index")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM l1_source_facets").fetchone() == (1,)
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='idx_l1_facet_lookup'").fetchall()

"""Check upgrades from days with untraceable scheduled diaries."""

import json
import sqlite3

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_upgrade_retires_only_untraceable_diaries_and_preserves_authored_notes(tmp_path):
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    path = tmp_path / "memory.db"
    cfg = _build_config(target, path)
    command.upgrade(cfg, "v82_task_scope")
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO episodes(episode_id, time_start, time_end, user_label, user_note,
                   slice_narrative, slice_sensory_detail, created_at, updated_at)
               VALUES('episode', 1, 2, 'my label', 'my note', 'generated', 'generated detail', 1, 1)"""
        )
        for key, ids, meta in (
            ("diary-day-2025-05-09", [], {
                "user_note": "authored", "review_history": [{"content": "unsafe", "user_note": "earlier"}],
            }),
            ("fingerprinted", [], {"diary_input_fingerprint": "old"}),
            ("diary-day-2025-05-10", ["safe"], {"diary_input_fingerprint": "attributed"}),
            ("regular", [], {}),
        ):
            db.execute(
                """INSERT INTO summaries(summary_id, summary_type, summary_category, period_start, period_end,
                     content, essence_prose, insight_key, insight_metadata, source_event_ids, source_event_count,
                     created_at, updated_at)
                   VALUES(?, 'temporal','day',1,2,'generated','generated',?,?,?,?,1,1)""",
                (key, key, json.dumps(meta), json.dumps(ids), len(ids)),
            )
            db.execute("INSERT INTO l3_summaries_fts VALUES(?, 'generated')", (key,))
            db.execute(
                """INSERT INTO l3_summary_chunks(chunk_id, summary_id, chunk_index, chunk_text, char_start,
                    char_end, token_estimate, created_at, updated_at) VALUES(?,?,0,'generated',0,9,1,1,1)""",
                (key, key),
            )

    for cycle in range(2):
        if cycle:
            command.downgrade(cfg, "v82_task_scope")
        command.upgrade(cfg, "v83_diary_evidence")
        with sqlite3.connect(path) as db:
            kept = {"regular", "diary-day-2025-05-10"}
            assert set(dict(db.execute("SELECT summary_id, content FROM summaries WHERE content!=''"))) == kept
            assert db.execute(
                """SELECT count(*) FROM summaries WHERE derivation_state='retired'
                   AND content='' AND essence_prose IS NULL"""
            ).fetchone() == (2,)
            for table in ("l3_summary_chunks", "l3_summaries_fts"):
                assert {row[0] for row in db.execute(f"SELECT summary_id FROM {table}")} == kept
            meta, = db.execute("SELECT insight_metadata FROM summaries WHERE summary_id='diary-day-2025-05-09'").fetchone()
            assert json.loads(meta) == {"user_note": "authored", "review_history": [{"user_note": "earlier"}]}
            assert db.execute(
                "SELECT slice_narrative, slice_sensory_detail, user_note, user_label FROM episodes"
            ).fetchone() == (None, None, "my note", "my label")


def test_upgrade_with_pending_note_retires_only_affected_diary_and_keeps_cleanup_links(tmp_path):
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    path = tmp_path / "memory.db"
    cfg = _build_config(target, path)
    command.upgrade(cfg, "v83_diary_evidence")
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO manual_entries(entry_id, created_at, event_at, body, l1_event_id, pending_l1_event_id)
               VALUES(?,1,2,'authored',?,?)""",
            [("edited", "old", "new"), ("unchanged", "kept", None)],
        )
        for key, source in (("affected", "old"), ("unaffected", "kept"), ("ordinary", "old")):
            meta = {} if key == "ordinary" else {"diary_input_fingerprint": key}
            db.execute(
                """INSERT INTO summaries(summary_id, summary_type, summary_category, period_start, period_end,
                     content, insight_key, insight_metadata, source_event_ids, source_event_count, created_at, updated_at)
                   VALUES(?, 'temporal','day',1,2,'generated',?,?,?,1,1,1)""",
                (key, key, json.dumps(meta), json.dumps([source])),
            )
            db.execute(
                """INSERT INTO summary_event_links(link_id, summary_id, event_id, link_role, created_at)
                   VALUES(?,?,?,'source',1)""", (key, key, source),
            )
        db.execute(
            """INSERT INTO episodes(episode_id, time_start, time_end, slice_narrative, diary_summary_id,
                   created_at, updated_at) VALUES('episode',1,2,'old narrative','affected',1,1)"""
        )

    for cycle in range(2):
        if cycle:
            command.downgrade(cfg, "v83_diary_evidence")
        command.upgrade(cfg, "v84_diary_note_guard")
        with sqlite3.connect(path) as db:
            db.execute("UPDATE manual_entries SET user_pinned=1 WHERE entry_id='unchanged'")
            assert dict(db.execute("SELECT summary_id, derivation_state FROM summaries")) == {
                "affected": "stale", "unaffected": "current", "ordinary": "current",
            }
            assert db.execute("SELECT diary_summary_id, slice_narrative FROM episodes").fetchone() == (None, None)
            assert db.execute("SELECT count(*) FROM summary_event_links").fetchone() == (3,)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE manual_entries SET exclude_from_llm=1 WHERE entry_id='unchanged'")
        assert db.execute("SELECT derivation_state FROM summaries WHERE summary_id='unaffected'").fetchone() == ("stale",)

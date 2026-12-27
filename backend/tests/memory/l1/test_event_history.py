"""Owner history contract shared by the two event providers."""
import sqlite3
from dataclasses import replace

import pytest
from magi_plugin_sdk.storage_models.source_facets import SOURCE_LABEL_FACETS

from magi.memory.evidence import L1RetrievalScope
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.source_facets import SourceFacet
from magi.memory.l1.storage.event_queries import _history_statement
from .test_event_repository import command, repository  # noqa: F401
from .test_mysql_event_repository import mysql_environment  # noqa: F401


@pytest.fixture(params=["sqlite", "mysql"])
def history_repository(request):
    name = "repository" if request.param == "sqlite" else "mysql_environment"
    return request.getfixturevalue(name)[0]


async def test_history_filters_before_order_and_stable_position(history_repository):
    repo = history_repository
    for event_id in ("a", "b", "c", "d", "e", "f", "g", "h"):
        item = command(event_id)
        item.event.timestamp = 11.0 if event_id == "h" else 10.0
        item.event.user_id = "other" if event_id == "e" else "owner"
        item.event.content = "查路线" if event_id == "a" else "body"
        metadata = {
            "activity_snapshot": {"title": "明天的路线" if event_id != "a" else ""},
            "source_connection_id": "B" if event_id == "c" else "A",
        }
        if event_id == "d":
            item = replace(item, evidence=replace(item.evidence, retrieval_scope=L1RetrievalScope.AUDIT_ONLY))
        await repo.append(replace(item, metadata=metadata, search_text=item.event.content))
    await repo.soft_delete_events(["g"], deleted_at=50)
    generation, mark = await repo.history_watermark()
    assert generation >= 0
    query = EventHistoryQuery(
        user_id="owner", watermark=mark, text="路线", source_connection_id="A",
        start=10, end=11, limit=2,
    )
    late = command("aa")
    late.event.user_id = "owner"
    late.event.timestamp = 10
    late.event.content = "查路线"
    await repo.append(replace(late, metadata={"source_connection_id": "A"}))

    async def ids(spec):
        return [record.event.event_id for record in await repo.query_event_history(spec)]

    assert await ids(query) == ["f", "b"]
    assert await ids(replace(query, seek=(10, "b"))) == ["a"]
    assert await ids(replace(query, seek=(10, "a"), direction="after")) == ["b", "f"]
    assert await ids(replace(query, seek=(11, "z"))) == ["f", "b"]
    assert await ids(replace(query, seek=(12, "a"))) == ["f", "b"]
    assert await ids(replace(query, seek=(9, "z"), direction="after")) == ["a", "b"]
    assert await ids(replace(query, seek=(11, "a"), direction="after")) == []
    assert await ids(replace(query, seek=(10, "a"))) == []
    assert await ids(replace(query, source_type="music")) == []
    assert await ids(replace(query, source_connection_id="B")) == ["c"]
    assert await ids(replace(query, text="%_")) == []
    assert await ids(replace(query, text='"')) == []
    mark = (await repo.history_watermark())[1]
    assert await ids(replace(query, seek=(10, "b"), watermark=mark)) == ["aa", "a"]


async def test_source_label_candidates_preserve_account_and_seek_order(history_repository):
    repo = history_repository
    for index, connection in enumerate(("home", "home", "work", "home")):
        key = f"track-{index}"
        item = command(key)
        item.event.source = "player"
        item.event.timestamp = 100.0 + index
        label = "Night%_Sky" if index < 3 else "Night sky"
        await repo.append(replace(
            item, metadata={"source_connection_id": connection},
            source_facets=(SourceFacet(key, "player", "music.album", text_value=label),),
        ))
    _, mark = await repo.history_watermark()
    spec = EventHistoryQuery(
        user_id="local_user", watermark=mark, source_type="player", source_connection_id="home",
        text="ght%_s", source_label_facets=SOURCE_LABEL_FACETS, limit=1,
    )

    async def ids(query):
        return [record.event.event_id for record in await repo.query_event_history(query)]

    assert await ids(spec) == ["track-1"]
    assert await ids(replace(spec, seek=(101.0, "track-1"))) == ["track-0"]
    assert await ids(replace(spec, source_connection_id="work")) == ["track-2"]
    assert await ids(replace(spec, source_label_facets=())) == []


def test_sqlite_deep_pages_seek_from_the_last_key_in_both_directions(request):
    """Count VM steps rather than wall time. EXPLAIN QUERY PLAN can look identical."""
    _, path = request.getfixturevalue("repository")
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        db.execute("""
            WITH RECURSIVE numbers(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM numbers WHERE n < 4000)
            INSERT INTO fact_events(
                event_id, timestamp, created_at, event_type, source, user_id, memory_domain,
                content, author_type, content_type, l1_retrieval_scope
            )
            SELECT printf('e%04d', n), n / 4, 1, 'note', 'journal', 'owner', 1,
                   'text', 1, 1, ? FROM numbers
        """, (int(L1RetrievalScope.FACT_AUTHORITATIVE),))

        def instructions(direction, position):
            steps = 0

            def tick():
                nonlocal steps
                steps += 1
                return 0

            sql, args = _history_statement(EventHistoryQuery(
                user_id="owner", watermark=4000, start=0, end=1001,
                seek=(position // 4, f"e{position:04d}"), direction=direction, limit=20,
            ))
            db.set_progress_handler(tick, 100)
            try:
                rows = db.execute(sql, args).fetchall()
            finally:
                db.set_progress_handler(None, 0)
            step = -1 if direction == "before" else 1
            assert [row["event_id"] for row in rows] == [f"e{position + step * i:04d}" for i in range(1, 21)]
            return steps

        assert instructions("before", 50) < 3 * instructions("before", 3950)
        assert instructions("after", 3950) < 3 * instructions("after", 50)


@pytest.mark.parametrize("bad", [{"limit": 102}, {"start": 2, "end": 2}, {"seek": (float("nan"), "id")}])
def test_history_rejects_invalid_position_and_size(bad):
    with pytest.raises(ValueError):
        EventHistoryQuery(user_id="owner", watermark=1, **bad)


def test_source_label_predicates_require_a_scoped_literal_and_known_facets():
    query = EventHistoryQuery(user_id="owner", watermark=4, source_type="music", text="album",
                              source_label_facets=SOURCE_LABEL_FACETS)
    for change in ({"source_type": None}, {"text": ""}, {"source_label_facets": ("provider.extra",)}):
        with pytest.raises(ValueError, match="Source label"):
            replace(query, **change)


@pytest.mark.parametrize("include_labels", [False, True])
async def test_mysql_history_emits_strict_key_instead_of_offset(include_labels):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from sqlalchemy.dialects import mysql
    from _shared.mysql_storage_plugin.events.queries import MysqlEventQueries

    class Connection:
        async def execute(self, statement):
            compiled = statement.compile(dialect=mysql.dialect())
            sql = str(compiled)
            assert "(magi_l1_events.timestamp, magi_l1_events.event_id) >" in sql
            assert "ORDER BY magi_l1_events.timestamp, magi_l1_events.event_id" in sql
            assert "OFFSET" not in sql and "json_extract" in sql
            assert ("EXISTS" in sql) == include_labels
            if include_labels:
                assert "magi_l1_facets.event_key = magi_l1_events.event_key" in sql
                assert "magi_l1_facets.source_key = magi_l1_events.source_key" in sql
                assert list(SOURCE_LABEL_FACETS) in compiled.params.values()
                assert "$.media_object.location" in compiled.params.values()
            return SimpleNamespace(mappings=lambda: [])

    class Repo(MysqlEventQueries):
        @asynccontextmanager
        async def _transaction(self):
            yield Connection()

    query = EventHistoryQuery(
        user_id="owner", watermark=4, text="路线", source_connection_id="a",
        source_type="music", source_label_facets=SOURCE_LABEL_FACETS if include_labels else (),
        direction="after", seek=(10, "x"),
    )
    assert await Repo(None, center_id="test").query_event_history(query) == []

"""One effective task preference per owner, persona, task and aspect."""

import asyncio

import pytest

from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore


@pytest.fixture
async def store(tmp_path):
    memory = L4ProceduralMemoryStore(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    await memory.initialize()
    try:
        yield memory
    finally:
        await memory.shutdown()


async def _write(store, when=1, **changes):
    fields = dict(
        user_id="u", persona_id="one", task_category="general", task_scope="周报",
        dimension="", preference="以后周报先写风险",
        turn_id=f"turn-{when}", accepted_at=when,
    )
    return await store.record_task_preference(**{**fields, **changes})


async def _read(store, **changes):
    fields = dict(user_id="u", persona_id="one", task_category="general", context_text="请起草周报", limit=1)
    return await store.get_task_preferences(**{**fields, **changes})


@pytest.mark.asyncio
async def test_scope_is_filtered_before_the_limit_and_cannot_be_recalled_as_a_workflow(store):
    first = await _write(store)
    for index in range(5):
        for offset, fields in enumerate([
            {"user_id": "other"}, {"persona_id": "two"}, {"task_category": "other"}, {"task_scope": "月报"},
        ]):
            assert await _write(store, 10 * (index + 1) + offset, dimension=f"d{index}", **fields)
    assert [item["skill_id"] for item in await _read(store)] == [first]
    for question in ("你好", "看一下日报", ""):
        assert await _read(store, context_text=question) == []
    assert await _read(store, persona_id="") == []
    assert await _read(store, limit=0) == []
    assert not await store.fetch_by_ids([first], full_lineage=True)
    assert not await store.bm25_search("风险")
    assert not await store.keyword_search("风险")
    assert not await store.query_strategies(query="风险")
    assert not await store.get_all_skills()
    assert await store.count_skills() == 0


@pytest.mark.asyncio
async def test_reverse_and_replacement_retire_one_dimension_without_erasing_other_rules(store):
    first = await _write(store)
    assert await _write(store, 2, preference="今后周报不要先写风险") == first
    result = await _read(store, limit=10)
    assert [item["summary"] for item in result] == ["今后周报不要先写风险"]
    assert await _write(store, 4, preference="今后周报先写结论") == first
    assert await _write(store, 3) is None
    second = await _write(store, 5, dimension="格式", preference="以后周报格式用表格")
    assert second != first
    rows = await _read(store, limit=10)
    assert [row["summary"] for row in rows] == ["以后周报格式用表格", "今后周报先写结论"]
    assert "风险" not in str(rows)
    assert await _write(store, 6, operation="withdraw", preference="撤回周报开头的要求") == first
    assert await _write(store, 4.5) is None
    assert [item["skill_id"] for item in await _read(store, limit=10)] == [second]


@pytest.mark.asyncio
async def test_latest_accepted_statement_wins_concurrent_delivery_and_replaying_old_receipt(store):
    first = await _write(store, 1, post_turn_effect_key="e1")
    await asyncio.gather(*(_write(store, n, preference=f"方案{n}", post_turn_effect_key=f"e{n}")
                           for n in (4, 2, 6, 3, 5)))
    assert await _write(store, 1, post_turn_effect_key="e1") == first
    assert [r["summary"] for r in await _read(store, limit=4)] == ["方案6"]
    await store.forget_source_events(["turn-6"])
    assert not await _read(store)
    assert not await _write(store, 6)


@pytest.mark.asyncio
async def test_task_cue_uses_normalized_literal_words_and_collision_free_owner_identity(store):
    first = await _write(store, task_scope="Port", user_id="a:b", persona_id="c")
    second = await _write(store, 2, task_scope="port", user_id="a", persona_id="b:c")
    assert first != second
    assert not await _read(store, context_text="a report", user_id="a:b", persona_id="c")
    rows = await _read(store, context_text="PORT, please", user_id="a:b", persona_id="c")
    assert [r["skill_id"] for r in rows] == [first]


@pytest.mark.asyncio
async def test_arbitrary_unscoped_or_invalid_candidates_cannot_install_a_default(store):
    for invalid in (
        {"operation": "unknown"}, {"user_id": ""}, {"task_scope": ""}, {"task_scope": "%"},
        {"persona_id": ""}, {"dimension": "!!!"}, {"accepted_at": float("nan")},
    ):
        assert not await _write(store, **invalid)
    assert not await _read(store)

@pytest.mark.asyncio
async def test_forgotten_default_has_no_text_index_or_stale_reinstatement(store):
    import sqlite3

    first = await _write(store, 2, source_event_ids=("m1",))
    assert await store.backfill_fts() == 0
    with sqlite3.connect(store.db_path) as db:
        assert not db.execute("SELECT 1 FROM l4_skills_fts WHERE skill_id=?", (first,)).fetchall()
    assert await store.forget_source_events(["m1"]) == 1
    assert not await _write(store, 1)
    assert not await _write(store, 3, source_event_ids=("m1",))
    assert await _read(store) == []
    assert await _write(store, 4)
    assert (await _read(store))[0]["revision"] == 2
    assert await store.clear()
    assert await _read(store) == []
    assert await _write(store, 1)
    assert (await _read(store))[0]["revision"] == 1


@pytest.mark.asyncio
async def test_deleting_former_instruction_cannot_erase_replacement_or_restore_previous_default(store):
    first = await _write(store, source_event_ids=("m1",))
    assert await _write(store, 2, preference="今后周报先写结论", source_event_ids=("m2",)) == first
    assert not await store.forget_source_events(["m1"])
    assert (await _read(store))[0]["source_event_ids"] == ["turn-2", "m2"]
    assert await store.forget_source_events(["m2"]) == 1
    assert not await _read(store)
    assert not await _write(store)

@pytest.mark.asyncio
async def test_live_learning_policy_controls_writes_and_reads(store):
    from magi.config.memory_models import MemorySettings

    settings = MemorySettings()
    store._memory_config_getter = lambda: settings
    assert await _write(store)
    settings.l4.enabled = False
    assert not await _write(store, 2, preference="do not install this instruction")
    assert not await _read(store)
    settings.l4.enabled = True
    assert (await _read(store))[0]["revision"] == 1


@pytest.mark.asyncio
async def test_rebuilding_procedure_search_cannot_index_a_user_instruction(store):
    await _write(store, task_scope="C++")
    await store.backfill_fts()
    assert not await _read(store, context_text="用 C# 写")
    assert (await _read(store, context_text="用 C++ 写"))[0]["summary"] == "以后周报先写风险"
    assert not await store.bm25_search("风险")

@pytest.mark.asyncio
async def test_user_instruction_is_never_counted_as_a_vector_source(store, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from magi.memory.embedding import vector_admin

    paths = SimpleNamespace(memory_db_path=Path(store.db_path), l1_memory_db_path=Path(store.db_path).with_name("l1"))
    monkeypatch.setattr(vector_admin, "get_runtime_paths", lambda: paths)
    assert await _write(store)
    assert (await vector_admin.collect_vector_rebuild_source_counts())["l4"] == 0
    assert (await vector_admin.collect_vector_ready_counts())["l4"] == 0

@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["set", "withdraw"])
@pytest.mark.parametrize("reverse", [False, True])
async def test_a_later_named_aspect_replaces_the_matching_unlabelled_default(store, action, reverse):
    old = {"when": 1, "preference": "以后周报格式用表格"}
    text = "以后周报格式改用列表" if action == "set" else "撤回周报格式的偏好"
    new = {"when": 3, "preference": text, "dimension": "格式", "operation": action}
    await _write(store, 2, dimension="顺序", preference="周报顺序先列风险")
    for item in ([new, old] if reverse else [old, new]):
        await _write(store, **item)
    rows = await _read(store, limit=6)
    assert [(r["dimension"], r["summary"]) for r in rows] == (
        ([("格式", text)] if action == "set" else []) + [("顺序", "周报顺序先列风险")]
    )
    await store.forget_source_events(["turn-3"])
    assert not await _write(store, 1.5, preference="周报格式先用表格")
    assert [r["dimension"] for r in await _read(store, limit=6)] == ["顺序"]
    assert await _write(store, 4, preference="今后周报开头用一句话")
    assert len(await _read(store, limit=6)) == 2

@pytest.mark.asyncio
async def test_late_unnamed_update_is_blocked_only_for_an_erased_scope(store):
    first = await _write(store, 10, preference="以后周报字号用 11", dimension="字号")
    assert first
    await store.forget_source_events(["turn-10"])
    assert not await _write(store, 7, preference="以后周报字号用 18")
    assert await _write(store, 7, preference="以后周报顺序先介绍风险", dimension="顺序")
    for changes in [{"user_id": "v"}, {"persona_id": "two"}, {"task_scope": "月报"}, {"task_category": "coding"}]:
        assert await _write(store, 4, **changes)
    assert await _write(store, 11, preference="以后周报字号用 17")
    assert await _write(store, 13, preference="以后周报字号用 13", dimension="字号")
    assert [r["summary"] for r in await _read(store, limit=10)] == ["以后周报字号用 13", "以后周报顺序先介绍风险"]
    assert await _write(store, 12, preference="以后周报格式用列表", dimension="格式")


@pytest.mark.asyncio
@pytest.mark.parametrize("order", [(1, 2, 3, 4, 5), (5, 1, 4, 3, 2), (4, 5, 3, 2, 1)])
async def test_scope_version_orders_all_slots_without_reviving_forgotten_rules(store, order):
    changes = {
        1: {},
        2: dict(dimension="字体", preference="以后周报字体用小四"),
        3: dict(dimension="格式", preference="以后周报格式用表格"),
        4: dict(operation="withdraw_scope", preference="撤回周报的全部默认设置", post_turn_effect_key="withdraw"),
        5: dict(dimension="格式", preference="以后周报格式用列表"),
    }
    for when in order:
        result = await _write(store, when, **changes[when])
        if when == 4:
            receipt = result
    assert receipt and receipt == await _write(store, 4, **changes[4])
    assert not await _write(store, 4, dimension="语言")
    assert await store.forget_source_events(["turn-4"]) == 1
    assert not await _write(store, 1)
    assert not await _write(store, 3.5, dimension="字体")
    assert not await _write(store, 3.5, dimension="顺序")
    assert not await _write(store, 3.5, operation="withdraw_scope")
    assert [r["summary"] for r in await _read(store, limit=10)] == ["以后周报格式用列表"]
    assert await _write(store, 6, dimension="语言", preference="以后周报语言用英文")


@pytest.mark.asyncio
async def test_scope_withdrawal_is_partitioned_and_serializes_with_late_writes(store):
    pairs = [
        (dict(user_id="other"), dict(user_id="other")),
        (dict(persona_id="other"), dict(persona_id="other")),
        (dict(task_category="other"), dict(task_category="other")),
        (dict(task_scope="月报"), dict(context_text="月报")),
    ]
    for create, _ in pairs:
        assert await _write(store, **create)
    await asyncio.gather(*(_write(store, n, dimension=f"a{n}") for n in range(1, 7)),
                         _write(store, 5, operation="withdraw_scope", preference="撤回周报的全部默认设置"))
    assert [row["dimension"] for row in await _read(store, limit=10)] == ["a6"]
    for _, read in pairs:
        assert len(await _read(store, **read)) == 1
    assert not await _write(store, 7, operation="withdraw_scope", dimension="a6")
    assert not await _write(store, 7, operation="set", dimension=("a6", "a7"))


@pytest.mark.asyncio
async def test_a_stale_enumeration_cannot_partially_remove_a_current_default(store):
    assert await _write(store, 1, dimension="格式", preference="以后周报格式用表格")
    assert await _write(store, 3, dimension="顺序", preference="以后周报顺序先写风险")
    assert not await _write(store, 2, operation="withdraw", dimension=("格式", "顺序"), preference="撤回周报格式和顺序的要求")
    assert [r["dimension"] for r in await _read(store, limit=10)] == ["顺序", "格式"]

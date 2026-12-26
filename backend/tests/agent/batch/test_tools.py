import sqlite3

import pytest

from magi.agent.batch.contracts import BatchItemStatus, BatchJobStatus, ItemOutcome
from magi.agent.batch.store import BatchStore
from magi.agent.batch.tool_selection import default_batch_tool_names
from magi.agent.batch.tools import (
    batch_create_tool,
    batch_item_update_tool,
    batch_review_tool,
)
from magi.tools.schema import ToolExecutionContext

_SCHEMA = """
CREATE TABLE batch_job (
    job_id TEXT PRIMARY KEY, title TEXT NOT NULL, owner TEXT NOT NULL,
    origin_session_id TEXT NOT NULL DEFAULT '', origin_turn_id TEXT NOT NULL DEFAULT '',
    handler_ref TEXT NOT NULL, handler_config TEXT NOT NULL DEFAULT '{}',
    seed_spec TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL,
    batch_size INTEGER NOT NULL DEFAULT 15, concurrency INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL
);
CREATE TABLE batch_item (
    job_id TEXT NOT NULL, item_id TEXT NOT NULL, input TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, result TEXT, error TEXT,
    review_reason TEXT, review_decision TEXT, lease_owner TEXT, lease_expires_at_ms INTEGER,
    updated_at_ms INTEGER NOT NULL, PRIMARY KEY (job_id, item_id)
);
CREATE INDEX idx_batch_item_job_status ON batch_item(job_id, status);
"""


@pytest.fixture
def store(tmp_path, monkeypatch):
    db = tmp_path / "batch.db"
    conn = sqlite3.connect(db)
    conn.executescript(_SCHEMA)
    conn.commit()
    conn.close()
    s = BatchStore(db_path=str(db))
    for mod in (batch_create_tool, batch_item_update_tool, batch_review_tool):
        monkeypatch.setattr(mod, "default_batch_store", lambda: s)
    return s


def _ctx(task_id=None, **env):
    return ToolExecutionContext(
        agent_id="a", workspace="/tmp", task_id=task_id,
        env_vars={"user_id": "local_user", "session_id": "", **env},
    )


class _FakeToolRegistry:
    def __init__(self, *extra_tools: str) -> None:
        self._tools = set(default_batch_tool_names()) | set(extra_tools)

    @staticmethod
    def resolve_tool_name(tool_name: str) -> str:
        return tool_name

    def get_tool(self, tool_name: str):
        return object() if tool_name in self._tools else None

    @staticmethod
    def is_skill(_skill_name: str) -> bool:
        return False


def _batch_create_tool(*extra_tools: str) -> batch_create_tool.BatchCreateTool:
    tool = batch_create_tool.BatchCreateTool()
    tool._tool_registry_ref = _FakeToolRegistry(*extra_tools)
    return tool


async def _seed_job(store, n_inputs):
    job = await store.create_job(
        title="t", owner="local_user", origin_session_id="", origin_turn_id="",
        handler_ref="h", handler_config={}, seed_spec={},
    )
    await store.add_items(job.job_id, [{"path": f"/{i}"} for i in range(n_inputs)])
    await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
    return job


@pytest.mark.asyncio
async def test_batch_create_persists_matching_seeds_and_reports_unavailable_kickoff(
    store, tmp_path, monkeypatch
):
    (tmp_path / "a.mkv").write_text("")
    (tmp_path / "b.mkv").write_text("")
    (tmp_path / "c.txt").write_text("")

    def unavailable_manager():
        raise RuntimeError("test manager is unavailable")

    monkeypatch.setattr(
        "magi.agent.background.provider.resolve_background_task_manager", unavailable_manager
    )
    tool = _batch_create_tool()
    res = await tool.execute(
        {
            "handler_ref": "movie-rename",
            "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]},
        },
        _ctx(user_id="local_user", session_id="s1", turn_id="u1"),
    )
    assert res.success
    job_id = res.data["job_id"]
    assert res.data["total_items"] == 2
    job = await store.get_job(job_id)
    assert job.owner == "local_user" and job.origin_session_id == "s1"
    assert job.status == BatchJobStatus.RUNNING
    pending = await store.list_by_status(job_id, BatchItemStatus.PENDING)
    assert sorted(item.input["path"] for item in pending) == [
        str(tmp_path / "a.mkv"),
        str(tmp_path / "b.mkv"),
    ]
    assert res.data["kickoff"] == "kickoff failed: RuntimeError: test manager is unavailable"
    assert job.origin_turn_id == "u1"


@pytest.mark.asyncio
async def test_batch_create_bad_seed(store):
    tool = _batch_create_tool()
    res = await tool.execute(
        {"handler_ref": "h", "seed_spec": {"source": "prompt"}}, _ctx()
    )
    assert not res.success
    assert res.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_batch_item_update_writes_back(store):
    job = await _seed_job(store, 2)
    leased = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", lease_ttl_ms=1, now_ms=1)
    tool = batch_item_update_tool.BatchItemUpdateTool()
    res = await tool.execute(
        {"job_id": job.job_id, "updates": [
            {"item_id": leased[0].item_id, "status": "done", "result": {"new": "X"}},
            {"item_id": leased[1].item_id, "status": "needs_review", "review_reason": "?"},
        ]},
        _ctx(task_id="A"),
    )
    assert res.success and res.data["applied"] == 2
    assert (await store.get_item(job.job_id, leased[0].item_id)).status == BatchItemStatus.DONE


@pytest.mark.asyncio
async def test_batch_item_update_bad_status(store):
    job = await _seed_job(store, 1)
    tool = batch_item_update_tool.BatchItemUpdateTool()
    res = await tool.execute(
        {"job_id": job.job_id, "updates": [{"item_id": "x", "status": "bogus"}]}, _ctx()
    )
    assert not res.success
    assert res.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_batch_review_approve_and_skip(store):
    job = await _seed_job(store, 2)
    leased = await store.lease_next_batch(job.job_id, limit=2, lease_owner="A", lease_ttl_ms=1, now_ms=1)
    await store.update_items(job.job_id, [
        ItemOutcome(item_id=leased[0].item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="?"),
        ItemOutcome(item_id=leased[1].item_id, status=BatchItemStatus.NEEDS_REVIEW, review_reason="?"),
    ], lease_owner="A")
    tool = batch_review_tool.BatchReviewTool()
    r1 = await tool.execute({"job_id": job.job_id, "item_id": leased[0].item_id, "decision": "approve"}, _ctx())
    r2 = await tool.execute({"job_id": job.job_id, "item_id": leased[1].item_id, "decision": "skip"}, _ctx())
    assert r1.data["applied"] is True and r2.data["applied"] is True
    assert (await store.get_item(job.job_id, leased[0].item_id)).status == BatchItemStatus.PENDING
    assert (await store.get_item(job.job_id, leased[1].item_id)).status == BatchItemStatus.SKIPPED


@pytest.mark.asyncio
async def test_batch_create_inline_handler_prompt(store, tmp_path):
    (tmp_path / "a.mkv").write_text("")
    tool = _batch_create_tool()
    res = await tool.execute(
        {"handler_prompt": "Rename each file to 'Title (Year)'.",
         "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]}},
        _ctx(user_id="local_user"),
    )
    assert res.success
    job = await store.get_job(res.data["job_id"])
    assert job.handler_ref == "inline"
    assert job.handler_config.get("prompt") == "Rename each file to 'Title (Year)'."


@pytest.mark.asyncio
async def test_batch_create_requires_handler(store):
    tool = _batch_create_tool()
    res = await tool.execute({"seed_spec": {"source": "fs", "root": "/tmp", "patterns": ["*.x"]}}, _ctx())
    assert not res.success
    assert res.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
@pytest.mark.parametrize("requested,expected", [(None, 3), (5, 5)])
async def test_batch_create_persists_default_or_explicit_concurrency(
    store, tmp_path, requested, expected
):
    (tmp_path / "a.mkv").write_text("")
    params = {
        "handler_prompt": "Rename each file.",
        "seed_spec": {"source": "fs", "root": str(tmp_path), "patterns": ["*.mkv"]},
    }
    if requested is not None:
        params["concurrency"] = requested
    result = await _batch_create_tool().execute(params, _ctx(user_id="local_user"))
    assert result.success
    assert result.data["total_items"] == 1
    assert (await store.get_job(result.data["job_id"])).concurrency == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requested_tool",
    [
        "missing-tool",
        "bash" if default_batch_tool_names()[2] == "powershell" else "powershell",
    ],
)
async def test_batch_create_rejects_unavailable_tool_override_before_persisting(
    store,
    tmp_path,
    requested_tool,
):
    (tmp_path / "a.txt").write_text("")
    tool = _batch_create_tool()

    result = await tool.execute(
        {
            "handler_prompt": "Process each file.",
            "handler_config": {"tools": [requested_tool]},
            "seed_spec": {
                "source": "fs",
                "root": str(tmp_path),
                "patterns": ["*.txt"],
            },
        },
        _ctx(user_id="local_user"),
    )

    assert result.success is False
    assert result.error_code == "INVALID_PARAMETERS"
    assert requested_tool in (result.error or "")
    for status in BatchJobStatus:
        assert await store.list_jobs_by_status(status) == []


@pytest.mark.asyncio
async def test_batch_create_persists_canonical_valid_tool_override(store, tmp_path):
    (tmp_path / "a.txt").write_text("")
    tool = _batch_create_tool("file_read")

    result = await tool.execute(
        {
            "handler_prompt": "Read each file.",
            "handler_config": {"tools": ["file_read", "file_read"]},
            "seed_spec": {
                "source": "fs",
                "root": str(tmp_path),
                "patterns": ["*.txt"],
            },
        },
        _ctx(user_id="local_user"),
    )

    assert result.success is True
    job = await store.get_job(result.data["job_id"])
    assert job.handler_config["tools"] == ["file_read", "batch_item_update"]


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [
    _ctx(), _ctx(task_id="other"), _ctx(task_id="A", user_id="other"), _ctx(task_id="A", session_id="s2"),
])
async def test_update_does_not_trust_supplied_lease_or_job(context, store):
    job = await _seed_job(store, 1)
    item, = await store.lease_next_batch(job.job_id, limit=1, lease_owner="A", lease_ttl_ms=1000)
    result = await batch_item_update_tool.BatchItemUpdateTool().execute(
        {"job_id": job.job_id, "lease_owner": "A", "updates": [{"item_id": item.item_id, "status": "done"}]},
        context,
    )
    assert not result.success
    assert await store.get_item(job.job_id, item.item_id) == item

from __future__ import annotations

from pathlib import Path

from magi.utils.runtime import RuntimePaths, ensure_default_chat_workspace_path


def test_runtime_paths_uses_split_storage_layout(tmp_path: Path) -> None:
    runtime_paths = RuntimePaths(base_dir=tmp_path / ".magi")

    assert runtime_paths.data_dir == tmp_path / ".magi" / "data"
    assert runtime_paths.runtime_dir == tmp_path / ".magi" / "runtime"
    assert runtime_paths.cache_dir == tmp_path / ".magi" / "cache"
    assert runtime_paths.workspaces_dir == tmp_path / ".magi" / "workspaces"
    assert runtime_paths.chat_workspace_dir == tmp_path / ".magi" / "chat-workspace"
    assert runtime_paths.chat_workspace_dir.is_dir()
    assert runtime_paths.memory_dir == tmp_path / ".magi" / "data" / "memory"
    assert runtime_paths.chat_dir == tmp_path / ".magi" / "data" / "chat"
    assert runtime_paths.resources_dir == tmp_path / ".magi" / "data" / "resources"
    assert runtime_paths.chat_resources_dir == tmp_path / ".magi" / "data" / "resources" / "chat"

    assert runtime_paths.chat_db_path == runtime_paths.chat_dir / "chat.db"
    assert runtime_paths.memory_db_path == runtime_paths.memory_dir / "memory.db"
    assert runtime_paths.l1_memory_db_path == runtime_paths.memory_dir / "l1_events.db"
    assert runtime_paths.runtime_trace_db_path == runtime_paths.runtime_dir / "runtime_trace.db"
    assert runtime_paths.scheduler_db_path == runtime_paths.runtime_dir / "scheduler.db"
    assert runtime_paths.message_queue_db_path == runtime_paths.runtime_dir / "message_queue.db"
    assert runtime_paths.llm_usage_db_path == runtime_paths.runtime_dir / "llm_usage.db"
    assert runtime_paths.plugin_cache_dir("screen_time") == (
        tmp_path / ".magi" / "cache" / "plugins" / "screen_time"
    )
    assert runtime_paths.workspace_bucket_dir("repo:demo") == (
        tmp_path / ".magi" / "workspaces" / "repo_demo"
    )


def test_ensure_default_chat_workspace_path_materializes_only_managed_default(
    tmp_path: Path, monkeypatch
) -> None:
    magi_home = tmp_path / ".magi"
    monkeypatch.setenv("MAGI_HOME", str(magi_home))
    managed_default = magi_home / "chat-workspace"
    assert not managed_default.exists()

    resolved = ensure_default_chat_workspace_path(str(managed_default))
    assert resolved == str(managed_default.resolve())
    assert managed_default.is_dir()

    custom_missing = tmp_path / "custom-missing"
    assert ensure_default_chat_workspace_path(str(custom_missing)) == str(custom_missing)
    assert not custom_missing.exists()

    assert ensure_default_chat_workspace_path(None) is None
    assert ensure_default_chat_workspace_path("   ") is None

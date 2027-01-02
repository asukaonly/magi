"""Validate cache-duration accounting against a populated usage ledger."""

from pathlib import Path
import sqlite3
import time

from alembic import command
import pytest

from magi.db.runner import MIGRATION_TARGETS, _build_config
from magi.llm.usage_store import LLMUsageStore


@pytest.mark.asyncio
async def test_upgrade_preserves_unavailable_durations_and_deduplication(tmp_path: Path) -> None:
    target = next(t for t in MIGRATION_TARGETS if t.name == "llm_usage")
    path = tmp_path / "usage.db"
    config = _build_config(target, path)
    command.upgrade(config, "v3")
    with sqlite3.connect(path) as db:
        db.execute(
            """
            INSERT INTO llm_usage (
                request_id, provider, model, request_kind, created_at, dispatch_id,
                cost_usd, cost_currency, cache_write_tokens, cache_write_1h_tokens
            ) VALUES ('old', 'openai', 'm', 'chat', ?, 'original', 0.1, 'USD', 300, 0)
            """, (time.time(),),
        )
    command.upgrade(config, "head")
    store = LLMUsageStore(path)
    await store.record_call({"request_id": "duplicate", "dispatch_id": "original"})
    await store.record_call({
        "request_id": "new", "dispatch_id": "second", "model": "m", "provider": "openai",
        "request_kind": "chat", "cache_write_tokens": 7, "cache_write_12h_tokens": 4,
    })
    totals = (await store.get_summary(days=1))["totals"]
    assert totals["total_calls"] == 2
    assert totals["cache_write_tokens"] == 307
    assert totals["cache_write_12h_tokens"] is None
    assert totals["total_cost_usd"] == pytest.approx(0.1)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT cache_write_12h_tokens FROM llm_usage ORDER BY id").fetchall() == [(None,), (4,)]
    command.downgrade(config, "v3")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT SUM(cache_write_tokens) FROM llm_usage").fetchone() == (307,)
        assert db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='idx_usage_dispatch'").fetchone() == (1,)

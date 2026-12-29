"""An unknown token count is independent of a known per-image or explicit charge."""

from __future__ import annotations

import pytest

from magi.llm.usage_store import LLMUsageStore


@pytest.mark.asyncio
async def test_task_usage_distinguishes_unknown_cost_from_unknown_tokens(tmp_path, ensure_db_schema):
    path = tmp_path / "usage.db"
    ensure_db_schema("llm_usage", str(path))
    ledger = LLMUsageStore(path)
    rows = [
        ("usd", "images", 0.35, "USD", None, None),
        ("tokens", "parent", None, None, 14, "d1"),
        ("incomplete-price", "parent", None, "USD", 25, "d2"),
        ("retry", "parent", 0.25, "CNY", 11, "d2"),
        ("zero-cost", "free", 0, "USD", 1, None),
        ("another", "images", 0.05, "USD", None, None),
    ]
    for request, branch, amount, currency, tokens, decision in rows:
        await ledger.record_call({
            "request_id": request, "dispatch_id": request, "provider": "p", "model": "model",
            "root_kind": "chat", "root_id": "turn", "branch_id": "internal-" + branch,
            "request_kind": "image_generation" if branch == "images" else "chat",
            "decision_id": decision, "attempt": 2 if request == "retry" else 1,
            "cost_usd": amount, "cost_currency": currency,
            "usage_available": tokens is not None, "total_tokens": tokens,
        })
    report = await LLMUsageStore(path).get_task_usage(root_kind="chat", root_id="turn")
    assert report is not None
    assert report.observed_decisions == 2
    assert report.dispatches == 6 and report.retries == 1 and report.auxiliary == 3
    assert report.unmetered == 2 and report.unpriced == 2
    assert report.known_tokens == 51
    assert {charge.currency: charge.amount for charge in report.cost_by_currency} == pytest.approx(
        {"USD": 0.40, "CNY": 0.25},
    )
    free = next(group for group in report.groups if group.branch_id == "internal-free")
    assert free.known_cost == 0 and free.cost_currency == "USD"
    assert {group.branch for group in report.groups} == {1, 2, 3}
    assert all(group.branch == 2 for group in report.groups if group.branch_id == "internal-parent")
    assert "internal-" not in report.model_dump_json()
    assert await ledger.get_task_usage(root_kind="background", root_id="turn") is None
    await ledger.clear_user_content()
    assert await ledger.get_task_usage(root_kind="chat", root_id="turn") is None

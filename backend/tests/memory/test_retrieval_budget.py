"""Fallback thresholds measure bytes and elapsed work independently."""

from magi.memory import retrieval_budget as budgets


def test_meter_counts_utf8_bytes_and_allows_short_scans(monkeypatch):
    monkeypatch.setattr(budgets.time, "monotonic", lambda: 101)
    meter = budgets.ReadMeter(budgets.RetrievalBudget(max_read_bytes=6), started=100)
    meter.charge("京")
    assert not meter.exhausted()
    meter.charge("都")
    assert meter.exhausted()


def test_meter_can_stop_a_slow_pass_with_little_payload(monkeypatch):
    monkeypatch.setattr(budgets.time, "monotonic", lambda: 150)
    assert budgets.ReadMeter(started=100).exhausted()


def test_checkpoint_respects_the_callers_remaining_allowance(monkeypatch):
    monkeypatch.setattr(budgets.time, "monotonic", lambda: 119.5)
    assert budgets.ReadMeter(started=110, deadline=120).exhausted()
    assert not budgets.ReadMeter(started=110, deadline=130).exhausted()
    assert not budgets.ReadMeter(started=110).exhausted()

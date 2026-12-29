"""Tests for terminal chat trace status normalization."""

from types import SimpleNamespace

import pytest

from magi.runtime_trace.chat_trace.utils import derive_children_status, span_status, turn_status
from magi_plugin_sdk.storage_models.chat_terminal import TERMINAL_CHAT_STATUSES


@pytest.mark.parametrize("status", sorted(TERMINAL_CHAT_STATUSES | {"running", "pending", "suspended"}))
def test_recorded_status_preserves_terminal_and_active_semantics(status: str) -> None:
    assert turn_status(status) == span_status(status) == status
    assert derive_children_status(
        [SimpleNamespace(status="completed"), SimpleNamespace(status=status)]
    ) == ("running" if status == "pending" else status)


@pytest.mark.parametrize("value", ["unknown", "TIMED_OUT", "success", "done", "error", "ok", "", None])
def test_only_observation_statuses_translate_to_a_child_outcome(value: str | None) -> None:
    assert turn_status(value) == "unknown"
    assert span_status(value) == {"ok": "completed", "error": "failed"}.get(value, "unknown")
    assert derive_children_status([SimpleNamespace(status=turn_status(value))]) == "uncertain"


def test_failed_child_is_not_hidden_by_completed_sibling() -> None:
    children = [
        SimpleNamespace(status="completed"),
        SimpleNamespace(status="failed"),
    ]

    assert derive_children_status(children) == "failed"

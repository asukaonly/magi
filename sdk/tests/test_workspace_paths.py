"""Deny-only traversal filters never hide the leading dot in protected paths."""

import pytest

from magi_plugin_sdk.workspace_paths import (
    is_sensitive_user_path,
    matches_exclude_path,
    scan_exclusions,
)


@pytest.mark.parametrize("relative", [".git/config", "./.git/config", ".env", "./.env.local", "a/.ssh/config"])
def test_protected_names_survive_normalization(relative, tmp_path):
    assert matches_exclude_path(relative, scan_exclusions(str(tmp_path)))
    assert is_sensitive_user_path(relative, str(tmp_path))


def test_managed_workspace_is_the_only_scannable_service_path(tmp_path, monkeypatch):
    home = tmp_path / "private"
    monkeypatch.setenv("MAGI_HOME", str(home))
    assert matches_exclude_path("private/agent.yaml", scan_exclusions(str(tmp_path)))
    assert is_sensitive_user_path("private/agent.yaml", str(tmp_path))
    assert not is_sensitive_user_path("notes.md", str(home / "chat-workspace"))
    assert is_sensitive_user_path(".env", str(home / "chat-workspace"))

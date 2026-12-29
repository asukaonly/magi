"""Validate shared code delegation identities and their filesystem scope."""

from pathlib import Path

import pytest

from magi_plugin_sdk.code_agent_paths import CodeAgentArtifactLocator, resolve_existing_workspace_session_dir
from magi_plugin_sdk.storage_models.chat_artifacts import CodeAgentArtifactPathError


def test_locator_and_cleanup_resolve_the_same_workspace_session(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    locator = CodeAgentArtifactLocator(workspace_root=root, session_id="owner", delegation_id="a" * 32)
    assert resolve_existing_workspace_session_dir(workspace_root=root, session_id="owner") == (root, None)
    artifact = locator.artifact_file("result.json", require_delegation=False)
    artifact.write_text("{}", encoding="utf-8")
    assert resolve_existing_workspace_session_dir(workspace_root=root, session_id="owner") == (root, locator.session_root)
    assert locator.artifact_file("result.json", require_delegation=True) == artifact
    with pytest.raises(CodeAgentArtifactPathError):
        locator.artifact_file("RESULT.json", require_delegation=True)


@pytest.mark.parametrize("component", [".", "..", "child/out", "../other"])
def test_invalid_subdirectories_never_alias_the_delegation(tmp_path: Path, component: str) -> None:
    locator = CodeAgentArtifactLocator(workspace_root=tmp_path.resolve(), session_id="owner", delegation_id="c" * 32)
    with pytest.raises(CodeAgentArtifactPathError):
        locator.ensure_delegation_child_dir(component)
    with pytest.raises(ValueError):
        CodeAgentArtifactLocator(workspace_root=tmp_path, session_id=component, delegation_id="c" * 32)

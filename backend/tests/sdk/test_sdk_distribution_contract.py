from __future__ import annotations

from importlib import import_module
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

import magi_plugin_sdk
from magi_plugin_sdk import subprocess as sdk_subprocess
from magi.tools.builtin import bash_tool, powershell_tool

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]


REPO_ROOT = Path(__file__).resolve().parents[3]
SDK_DISTRIBUTION_NAME = "magi-plugin-sdk"
SDK_PLUGIN_CONTRACT_VERSION = Version("0.2.11")


def _project_metadata(project_dir: str) -> dict[str, object]:
    pyproject_path = REPO_ROOT / project_dir / "pyproject.toml"
    parsed = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    return parsed["project"]


def _backend_sdk_requirement() -> Requirement:
    dependencies = _project_metadata("backend")["dependencies"]
    assert isinstance(dependencies, list)
    matches = [
        Requirement(value)
        for value in dependencies
        if canonicalize_name(Requirement(value).name) == canonicalize_name(SDK_DISTRIBUTION_NAME)
    ]
    assert len(matches) == 1
    return matches[0]


def test_sdk_runtime_version_matches_distribution_metadata() -> None:
    sdk_project = _project_metadata("sdk")

    assert sdk_project["name"] == SDK_DISTRIBUTION_NAME
    assert magi_plugin_sdk.__version__ == sdk_project["version"]


def test_backend_requires_the_current_plugin_sdk_contract() -> None:
    sdk_version = Version(str(_project_metadata("sdk")["version"]))
    requirement = _backend_sdk_requirement()

    assert requirement.url is None
    assert requirement.marker is None
    assert not requirement.extras
    assert requirement.specifier.contains(SDK_PLUGIN_CONTRACT_VERSION)
    assert not requirement.specifier.contains(Version("0.2.0"))
    assert not requirement.specifier.contains(Version("0.2.1"))
    assert not requirement.specifier.contains(Version("0.2.2"))
    assert not requirement.specifier.contains(Version("0.2.3"))
    assert not requirement.specifier.contains(Version("0.2.4"))
    assert not requirement.specifier.contains(Version("0.2.5"))
    assert not requirement.specifier.contains(Version("0.2.6"))
    assert not requirement.specifier.contains(Version("0.2.7"))
    assert not requirement.specifier.contains(Version("0.2.8"))
    assert not requirement.specifier.contains(Version("0.2.9"))
    assert not requirement.specifier.contains(Version("0.2.10"))
    assert not requirement.specifier.contains(Version("0.3.0"))
    assert requirement.specifier.contains(sdk_version)
    audit_requirement = (REPO_ROOT / "scripts/security-audit-requirements.txt").read_text().strip()
    assert audit_requirement in _project_metadata("backend")["optional-dependencies"]["dev"]


def test_relational_chat_workflows_are_a_separate_provider_dependency() -> None:
    from magi_chat_storage.relational_store import RelationalChatRepository
    from magi_plugin_sdk.storage_ports.chat_reads import ChatStorageReads
    from magi_plugin_sdk.worker_imports import LibraryPackageFinder

    def requirements(project_dir: str) -> dict[str, Requirement]:
        dependencies = _project_metadata(project_dir)["dependencies"]
        assert isinstance(dependencies, list)
        return {req.name: req for req in map(Requirement, dependencies)}

    library = _project_metadata("chat-storage")
    assert library["name"] == "magi-chat-storage"
    assert "magi-chat-storage" not in requirements("sdk")
    assert SDK_PLUGIN_CONTRACT_VERSION in requirements("chat-storage")[SDK_DISTRIBUTION_NAME].specifier
    assert Version("0.2.10") not in requirements("chat-storage")[SDK_DISTRIBUTION_NAME].specifier
    assert Version(str(library["version"])) in requirements("backend")["magi-chat-storage"].specifier
    assert Version("0.1.0") not in requirements("backend")["magi-chat-storage"].specifier
    with pytest.raises(ValueError, match="Invalid library import namespace"):
        LibraryPackageFinder([REPO_ROOT / "chat-storage/src/magi_chat_storage"])
    with pytest.raises(ModuleNotFoundError):
        import_module("magi_plugin_sdk.storage_chat.relational_store")
    assert RelationalChatRepository.__module__ == "magi_chat_storage.relational_store"
    assert ChatStorageReads.__module__ == "magi_plugin_sdk.storage_ports.chat_reads"


def test_host_tools_and_sdk_public_exports_share_implementations() -> None:
    assert bash_tool.BoundedStreamOutput is sdk_subprocess.BoundedStreamOutput
    assert bash_tool.BoundedSubprocessResult is sdk_subprocess.BoundedSubprocessResult
    assert bash_tool.run_bounded_subprocess is sdk_subprocess.run_bounded_subprocess
    assert powershell_tool.run_bounded_subprocess is sdk_subprocess.run_bounded_subprocess

    import magi_plugin_sdk.fs as sdk_fs

    for name in ["path_is_link", "list_managed_directory_names"]:
        assert name in magi_plugin_sdk.__all__
        assert getattr(magi_plugin_sdk, name) is getattr(sdk_fs, name)

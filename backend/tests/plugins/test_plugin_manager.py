from __future__ import annotations

from pathlib import Path
import sys
import asyncio
import threading

import pytest

from magi.utils.runtime import RuntimePaths
from runtime_fixtures import instantiate_fixture_plugin, bind_fixture_plugin

from magi.config.models import AppConfig, PluginSettings
from magi.plugins import Plugin
from magi.plugins import dependency_installation as dependency_installation_module
from magi.plugins import package_files as package_files_module
from magi.plugins.dependency_installation import (
    PLUGIN_DEPENDENCY_PYTHON_ENV,
    _build_dependency_install_command,
    _filter_installable_dependencies,
    _run_dependency_install_with_progress,
)
from magi.plugins.package_staging import _resolve_plugin_destination
from magi.plugins.discovery import load_plugin_manifest
from magi.plugins.package_files import replace_plugin_directory
from magi.plugins.package_identity import (
    compute_installed_package_sha256,
    compute_installed_source_sha256,
    compute_package_sha256,
    purge_plugin_bytecode_caches,
)
from magi.plugins.manager import PluginManager, build_plugin_runtime
from magi.plugins.projections import PluginProjectionService
from magi.plugins.sources import SourceRegistry
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk import (
    PluginManifest,
    PluginPackageState,
    TemporalSummarySourceFeatures,
)


@pytest.fixture(autouse=True)
def isolated_connection_store(monkeypatch, tmp_path):
    paths = RuntimePaths(base_dir=tmp_path / "runtime")
    monkeypatch.setattr("magi.plugins.connections.get_runtime_paths", lambda: paths)


def _connect(manager, plugin_id, *, enabled=True):
    return manager.create_connection(plugin_id, display_name="Test account", enabled=enabled)


def _apply_updates(config: AppConfig, updates: dict[str, object]) -> None:
    for path, value in updates.items():
        current = config
        parts = path.split(".")
        for part in parts[:-1]:
            if hasattr(current, part):
                current = getattr(current, part)
                continue
            if isinstance(current, dict):
                current = current.setdefault(part, {})
                continue
            raise KeyError(part)
        last = parts[-1]
        if isinstance(current, dict):
            current[last] = value
        else:
            setattr(current, last, value)


def _patch_plugin_config(
    monkeypatch: pytest.MonkeyPatch,
    config: AppConfig,
) -> None:
    def apply(updates: dict[str, object]) -> bool:
        _apply_updates(config, updates)
        return True

    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr("magi.plugins.manager.save_config", apply)
    monkeypatch.setattr("magi.config.get_config", lambda: config)
    monkeypatch.setattr("magi.config.save_config", apply)
    monkeypatch.setattr(
        "magi.config.delete_plugin_package",
        lambda plugin_id: config.plugins.packages.pop(plugin_id, None) is not None,
    )


def _configure_registry_update(
    config: AppConfig,
    *,
    installed_manifest: PluginManifest,
    incoming_dir: Path,
) -> dict[str, object]:
    plugin_id = installed_manifest.plugin_id
    registry_url = "https://example.test/registry.json"
    repo_url = "https://github.com/example/plugins.git"
    configured = config.plugins.packages.get(
        plugin_id,
        PluginSettings(
            trusted=True,
            source="external",
            manifest_path=installed_manifest.manifest_path,
        ),
    )
    if isinstance(configured, dict):
        configured = PluginSettings.model_validate(configured)
    installed_dir = Path(installed_manifest.plugin_dir)
    purge_plugin_bytecode_caches(installed_dir)
    config.plugins.packages[plugin_id] = configured.model_copy(
        update={
            "enabled": True,
            "trusted": True,
            "source": "external",
            "manifest_path": installed_manifest.manifest_path,
            "install_origin": "registry",
            "registry_source": registry_url,
            "registry_repo_url": repo_url,
            "package_sha256": compute_installed_source_sha256(installed_dir),
            "installed_package_sha256": compute_installed_package_sha256(
                installed_dir
            ),
        }
    )
    return {
        "install_origin": "registry",
        "registry_source": registry_url,
        "registry_repo_url": repo_url,
        "package_sha256": compute_package_sha256(incoming_dir),
        "expected_registry_update_source": (registry_url, repo_url),
    }


def _write_external_tool_plugin(base: Path) -> None:
    plugin_dir = base / "external-tool"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.toml").write_text(
        """
[plugin]
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
id = "external-tool"
name = "External Tool"
version = "1.0.0"
description = "External test plugin"
author = "Test"
entry_module = "plugin"
entry_class = "ExternalToolPlugin"
official = false
contribution_types = ["tool"]
""".strip(),
        encoding="utf-8",
    )
    (plugin_dir / "plugin.py").write_text(
        """from magi_plugin_sdk import Plugin
from magi_plugin_sdk.tools import Tool, ToolSchema, ToolExecutionContext, ToolResult

class ExternalHelloTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="external-hello",
            description="Say hello",
            category="test",
            effect_class="read_only",
            effect_replay_policy="read_only",
        )

    async def execute(self, parameters, context: ToolExecutionContext) -> ToolResult:
        return ToolResult(success=True, data={"message": "hello"})

class ExternalToolPlugin(Plugin):
    def get_tools(self):
        return [ExternalHelloTool]
""".strip(),
        encoding="utf-8",
    )


def _write_reload_test_plugin(base: Path, *, imported_name: str, imported_value: int) -> None:
    plugin_dir = base / "reload-test"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.toml").write_text(
        """
[plugin]
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
id = "reload-test"
name = "Reload Test"
version = "1.0.0"
description = "Reload behavior test plugin"
author = "Test"
entry_module = "plugin"
entry_class = "ReloadTestPlugin"
official = false
contribution_types = []
""".strip(),
        encoding="utf-8",
    )
    (plugin_dir / "reader.py").write_text(f"{imported_name} = {imported_value}\n", encoding="utf-8")
    (plugin_dir / "plugin.py").write_text(
        f"""from magi_plugin_sdk import Plugin
from .reader import {imported_name}

class ReloadTestPlugin(Plugin):
    def __init__(self):
        self.marker = {imported_name}

    def get_tools(self):
        return []
""".strip(),
        encoding="utf-8",
    )


def _write_install_test_plugin(
    base: Path,
    *,
    plugin_id: str,
    version: str,
    marker: str,
    dependencies: list[str] | None = None,
    fail_on_import: bool = False,
) -> Path:
    plugin_dir = base / plugin_id
    plugin_dir.mkdir(parents=True, exist_ok=True)
    dependencies_line = ""
    if dependencies:
        quoted = ", ".join(f'"{item}"' for item in dependencies)
        dependencies_line = f"\ndependencies = [{quoted}]"
    (plugin_dir / "plugin.toml").write_text(
        f"""
[plugin]
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
id = "{plugin_id}"
name = "Install Test"
version = "{version}"
description = "Install behavior test plugin"
author = "Test"
entry_module = "plugin"
entry_class = "InstallTestPlugin"
official = false
contribution_types = []{dependencies_line}
""".strip(),
        encoding="utf-8",
    )
    plugin_source = (
        'raise RuntimeError("new plugin failed to load")'
        if fail_on_import
        else f"""from magi_plugin_sdk import Plugin

class InstallTestPlugin(Plugin):
    marker = \"{marker}\"

    def get_tools(self):
        return []
""".strip()
    )
    (plugin_dir / "plugin.py").write_text(plugin_source, encoding="utf-8")
    return plugin_dir


def _write_install_test_library(
    base: Path,
    *,
    plugin_id: str,
    version: str,
    marker: str,
) -> Path:
    plugin_dir = base / plugin_id
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.toml").write_text(
        f"""
[plugin]
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
id = "{plugin_id}"
name = "Install Test Library"
version = "{version}"
description = "Install dependency race test library"
author = "Test"
official = false
kind = "library"
contribution_types = []
""".strip(),
        encoding="utf-8",
    )
    (plugin_dir / "__init__.py").write_text(
        f'MARKER = "{marker}"\n',
        encoding="utf-8",
    )
    return plugin_dir


def _write_install_test_consumer(
    base: Path,
    *,
    plugin_id: str,
    library_id: str,
) -> Path:
    plugin_dir = base / plugin_id
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.toml").write_text(
        f"""
[plugin]
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
id = "{plugin_id}"
name = "Install Test Consumer"
version = "1.0.0"
description = "Install dependency race test consumer"
author = "Test"
entry_module = "plugin"
entry_class = "InstallTestConsumer"
official = false
contribution_types = []
depends_on = ["{library_id}"]
""".strip(),
        encoding="utf-8",
    )
    (plugin_dir / "plugin.py").write_text(
        """from magi_plugin_sdk import Plugin


class InstallTestConsumer(Plugin):
    pass
""".strip(),
        encoding="utf-8",
    )
    return plugin_dir


def test_plugin_manager_persists_newly_discovered_plugins_as_disabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _write_external_tool_plugin(tmp_path)
    config = AppConfig()
    tool_registry = ToolRegistry()

    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr(
        "magi.plugins.manager.save_config", lambda updates: _apply_updates(config, updates) or True
    )

    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=tool_registry,
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[tmp_path],
    )

    packages = manager.scan(persist_discovery=True)
    assert packages[0].enabled is False
    package_settings = config.plugins.packages["external-tool"]
    if isinstance(package_settings, dict):
        assert "enabled" not in package_settings
        assert package_settings["trusted"] is False
    else:
        assert "enabled" not in package_settings.model_dump()
        assert package_settings.trusted is False


def test_core_tools_plugin_registers_memory_query_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    config = AppConfig()
    config.plugins.packages["core-tools"] = PluginSettings(
        trusted=True,
        source="builtin",
    )
    tool_registry = ToolRegistry()

    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr(
        "magi.plugins.manager.save_config", lambda updates: _apply_updates(config, updates) or True
    )

    builtin_plugins_root = Path(__file__).resolve().parents[3] / "plugins"
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=tool_registry,
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[builtin_plugins_root],
    )

    packages = manager.scan(persist_discovery=False)
    assert any(item.manifest.plugin_id == "core-tools" for item in packages)

    manager.activate_enabled_plugins()

    assert "memory_query" in tool_registry.list_tools()
    assert not {"todo_write", "enter_plan_mode", "exit_plan_mode", "request_reasoning_depth"}.intersection(
        tool_registry.list_tools()
    )


def test_plugin_manager_reload_clears_cached_plugin_submodules(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _write_reload_test_plugin(tmp_path, imported_name="VALUE", imported_value=1)
    config = AppConfig()
    config.plugins.packages["reload-test"] = PluginSettings(
        trusted=True,
        source="external",
        manifest_path=str(tmp_path / "reload-test" / "plugin.toml"),
    )
    tool_registry = ToolRegistry()

    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr(
        "magi.plugins.manager.save_config", lambda updates: _apply_updates(config, updates) or True
    )

    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=tool_registry,
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[tmp_path],
    )

    manager.scan(persist_discovery=True)
    connection = _connect(manager, "reload-test")
    manager.activate_enabled_plugins()

    assert manager.get_connection_plugin(connection.connection_id).marker == 1
    assert "magi_plugin_reload_test.reader" in sys.modules

    _write_reload_test_plugin(tmp_path, imported_name="DETECT_STEAM_ROOT", imported_value=2)
    manager.reload_plugin("reload-test")

    assert manager.get_connection_plugin(connection.connection_id).marker == 2
    reader_module = sys.modules["magi_plugin_reload_test.reader"]
    assert getattr(reader_module, "DETECT_STEAM_ROOT") == 2
    assert not hasattr(reader_module, "VALUE")


def test_install_plugin_from_directory_keeps_existing_plugin_until_staging_ready(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    source_root = tmp_path / "incoming"
    existing_dir = _write_install_test_plugin(
        user_root,
        plugin_id="swap-test",
        version="1.0.0",
        marker="old-version",
    )
    incoming_dir = _write_install_test_plugin(
        source_root,
        plugin_id="swap-test",
        version="2.0.0",
        marker="new-version",
        dependencies=["broken-dependency"],
    )

    config = AppConfig()
    tool_registry = ToolRegistry()

    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)

    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=tool_registry,
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )
    manager.scan(persist_discovery=True)
    existing_state = manager.get_package("swap-test")
    assert existing_state is not None
    update_kwargs = _configure_registry_update(
        config,
        installed_manifest=existing_state.manifest,
        incoming_dir=incoming_dir,
    )

    unload_calls: list[str] = []
    original_unload = manager.unload_plugin

    def tracking_unload(plugin_id: str) -> None:
        unload_calls.append(plugin_id)
        original_unload(plugin_id)

    monkeypatch.setattr(manager, "unload_plugin", tracking_unload)

    def fail_install_dependencies(
        dependencies: list[str],
        plugin_dir: Path,
        **_kwargs: object,
    ) -> None:
        _ = dependencies, plugin_dir
        raise RuntimeError("dependency install failed")

    monkeypatch.setattr(
        PluginManager, "_install_dependencies", staticmethod(fail_install_dependencies)
    )

    with pytest.raises(RuntimeError, match="dependency install failed"):
        manager.install_plugin_from_directory(
            incoming_dir,
            **update_kwargs,
        )

    assert unload_calls == []
    assert existing_dir.exists()
    assert "old-version" in (existing_dir / "plugin.py").read_text(encoding="utf-8")
    assert "new-version" not in (existing_dir / "plugin.py").read_text(encoding="utf-8")
    assert not list(user_root.glob(".swap-test-*"))
    assert not list(tmp_path.glob(".user-plugins-swap-test-*"))


@pytest.mark.parametrize("entry", ["directory", "archive"])
@pytest.mark.parametrize("scenario", ["new", "existing", "unbound-dependency"])
def test_local_install_admission_preserves_disk_state_and_reports_only_committed_success(
    monkeypatch, tmp_path, entry, scenario
):
    import zipfile

    user_root = tmp_path / "user-plugins"
    config = AppConfig()
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )
    progress = []
    archives = []
    plugin_id = "local-install"

    def install(source):
        def report(stage, message, percent):
            progress.append((stage, percent))
        if entry == "directory":
            return manager.install_plugin_from_directory(source, progress_reporter=report)
        archive_path = tmp_path / f"input-{len(archives)}.zip"
        archives.append(archive_path)
        with zipfile.ZipFile(archive_path, "w") as archive:
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(source.parent))
        inspection = manager.inspect_plugin_archive(archive_path)
        return manager.install_plugin_from_archive(
            archive_path,
            expected_package_sha256=inspection.package_sha256,
            consented_capabilities=[],
            progress_reporter=report,
        )

    if scenario == "existing":
        previous = _write_install_test_plugin(
            tmp_path / "old", plugin_id=plugin_id, version="1.0.0", marker="old"
        )
        install(previous)
    if scenario == "unbound-dependency":
        incoming = _write_install_test_consumer(
            tmp_path / "incoming", plugin_id=plugin_id, library_id="missing-library"
        )
    else:
        incoming = _write_install_test_plugin(
            tmp_path / "incoming", plugin_id=plugin_id, version="2.0.0", marker="new"
        )
    installed = user_root / plugin_id
    before_files = {path.name: path.read_bytes() for path in installed.glob("*") if path.is_file()}
    before_config = config.model_copy(deep=True)
    progress.clear()
    if scenario == "new":
        state = install(incoming)
        assert state.manifest.plugin_id == plugin_id
        assert state.manifest.version == "2.0.0"
        assert state.enabled is False and state.loaded is False
        assert manager.connection_store.list(plugin_id) == []
        assert (installed / "plugin.toml").read_bytes() == (incoming / "plugin.toml").read_bytes()
        assert (installed / "plugin.py").read_bytes() == (incoming / "plugin.py").read_bytes()
        assert plugin_id in config.plugins.packages
        assert [stage for stage, _ in progress] == (
            ["validate", "stage", "scan", "completed"]
            if entry == "directory"
            else ["extract", "stage", "scan", "completed"]
        )
        assert progress[-1] == ("completed", 100.0)
    else:
        message = (
            "Cannot replace an installed plugin"
            if scenario == "existing"
            else "installed from the marketplace"
        )
        with pytest.raises(ValueError, match=message):
            install(incoming)
        assert {
            path.name: path.read_bytes() for path in installed.glob("*") if path.is_file()
        } == before_files
        assert config == before_config
        assert "completed" not in [stage for stage, _ in progress]
        if scenario == "existing":
            assert manager.get_package(plugin_id).manifest.version == "1.0.0"
        else:
            assert manager.get_package(plugin_id) is None
            assert not installed.exists()


def test_plugin_lifecycle_prepares_concurrently_but_rejects_stale_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    plugin_id = "serialized-install"
    first_source = _write_install_test_plugin(
        tmp_path / "incoming-first",
        plugin_id=plugin_id,
        version="1.0.0",
        marker="first",
    )
    second_source = _write_install_test_plugin(
        tmp_path / "incoming-second",
        plugin_id=plugin_id,
        version="2.0.0",
        marker="second",
    )
    config = AppConfig()
    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr("magi.config.get_config", lambda: config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)

    config_versions: list[str] = []

    def record_config(updates: dict[str, object]) -> bool:
        digest = updates.get(f"plugins.packages.{plugin_id}.package_sha256")
        if digest:
            version = "1.0.0" if digest == compute_package_sha256(first_source) else "2.0.0"
            config_versions.append(version)
        _apply_updates(config, updates)
        return True

    monkeypatch.setattr("magi.plugins.manager.save_config", record_config)
    monkeypatch.setattr("magi.config.save_config", record_config)

    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )

    first_staged = threading.Event()
    release_first = threading.Event()
    second_staged = threading.Event()
    release_second = threading.Event()
    progress_events: list[tuple[str, str]] = []
    progress_lock = threading.Lock()

    def reporter(label: str):
        def report(stage: str, _message: str, _progress: float | None) -> None:
            with progress_lock:
                progress_events.append((label, stage))
            if label == "first" and stage == "stage":
                first_staged.set()
                if not release_first.wait(timeout=5):
                    raise TimeoutError("Timed out waiting to release the first install")
            if label == "second" and stage == "stage":
                second_staged.set()
                if not release_second.wait(timeout=5):
                    raise TimeoutError("Timed out waiting to release the second install")

        return report

    results: dict[str, PluginPackageState] = {}
    errors: list[BaseException] = []

    def install(label: str, source: Path) -> None:
        try:
            results[label] = manager.install_plugin_from_directory(
                source,
                progress_reporter=reporter(label),
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    first_thread = threading.Thread(
        target=install,
        args=("first", first_source),
        daemon=True,
    )
    second_thread = threading.Thread(
        target=install,
        args=("second", second_source),
        daemon=True,
    )
    first_thread.start()
    assert first_staged.wait(timeout=5)
    second_thread.start()

    assert second_staged.wait(timeout=0.5)
    release_first.set()
    first_thread.join(timeout=5)
    release_second.set()
    second_thread.join(timeout=5)

    assert first_thread.is_alive() is False
    assert second_thread.is_alive() is False
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    assert "Cannot replace an installed plugin" in str(errors[0])
    assert ("first", "stage") in progress_events
    assert ("second", "stage") in progress_events
    assert config_versions == ["1.0.0"]
    assert results["first"].manifest.version == "1.0.0"
    assert "second" not in results
    final_state = manager.get_package(plugin_id)
    assert final_state is not None
    assert final_state.manifest.version == "1.0.0"
    assert final_state.enabled is False
    assert final_state.trusted is False
    assert not [plugin for plugin in manager.iter_loaded_plugins() if plugin.plugin_id == plugin_id]
    manager.authorize_package(
        plugin_id,
        expected_package_sha256=PluginSettings.model_validate(config.plugins.packages[plugin_id]).package_sha256,
        expected_capabilities=final_state.manifest.capabilities,
        expected_execution_mode=final_state.manifest.execution_mode,
    )
    connection = _connect(manager, plugin_id)
    assert manager.get_connection_plugin(connection.connection_id).marker == "first"
    assert 'version = "1.0.0"' in (user_root / plugin_id / "plugin.toml").read_text(
        encoding="utf-8"
    )


def test_plugin_install_rejects_state_changed_during_preparation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    plugin_id = "state-generation-install"
    initial_source = _write_install_test_plugin(
        tmp_path / "incoming-initial",
        plugin_id=plugin_id,
        version="1.0.0",
        marker="initial",
    )
    update_source = _write_install_test_plugin(
        tmp_path / "incoming-update",
        plugin_id=plugin_id,
        version="2.0.0",
        marker="update",
    )
    config = AppConfig()
    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr("magi.config.get_config", lambda: config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)

    def save(updates: dict[str, object]) -> bool:
        _apply_updates(config, updates)
        return True

    monkeypatch.setattr("magi.plugins.manager.save_config", save)
    monkeypatch.setattr("magi.config.save_config", save)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )
    manager.install_plugin_from_directory(initial_source)
    initial_state = manager.get_package(plugin_id)
    assert initial_state is not None
    update_kwargs = _configure_registry_update(
        config,
        installed_manifest=initial_state.manifest,
        incoming_dir=update_source,
    )
    preparation_started = threading.Event()
    release_preparation = threading.Event()
    errors: list[BaseException] = []

    def reporter(stage: str, _message: str, _progress: float | None) -> None:
        if stage == "stage":
            preparation_started.set()
            if not release_preparation.wait(timeout=5):
                raise TimeoutError("Timed out waiting to release plugin preparation")

    def install_update() -> None:
        try:
            manager.install_plugin_from_directory(
                update_source,
                progress_reporter=reporter,
                **update_kwargs,
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    install_thread = threading.Thread(target=install_update, daemon=True)
    install_thread.start()
    assert preparation_started.wait(timeout=5)
    config.plugins.packages[plugin_id].trusted = False
    manager.scan(persist_discovery=False)
    release_preparation.set()
    install_thread.join(timeout=5)

    assert install_thread.is_alive() is False
    assert len(errors) == 1
    assert "target changed" in str(errors[0])
    state = manager.get_package(plugin_id)
    assert state is not None
    assert state.manifest.version == "1.0.0"
    assert state.trusted is False
    assert 'version = "1.0.0"' in (user_root / plugin_id / "plugin.toml").read_text(
        encoding="utf-8"
    )


def test_plugin_install_rejects_dependency_replaced_during_preparation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    library_id = "shared-library"
    consumer_id = "dependency-race-consumer"
    initial_library = _write_install_test_library(
        user_root,
        plugin_id=library_id,
        version="1.0.0",
        marker="initial",
    )
    replacement_library = _write_install_test_library(
        tmp_path / "replacement",
        plugin_id=library_id,
        version="2.0.0",
        marker="replacement",
    )
    incoming_consumer = _write_install_test_consumer(
        tmp_path / "incoming",
        plugin_id=consumer_id,
        library_id=library_id,
    )
    registry_url = "https://example.test/registry.json"
    repo_url = "https://github.com/example/plugins.git"
    config = AppConfig()
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )
    manager.scan(persist_discovery=True)
    initial_state = manager.get_package(library_id)
    assert initial_state is not None
    dependency_package_sha256 = compute_installed_source_sha256(initial_library)
    dependency_installed_package_sha256 = compute_installed_package_sha256(
        initial_library
    )
    consumer_package_sha256 = compute_package_sha256(incoming_consumer)
    config.plugins.packages[library_id] = PluginSettings(
        trusted=True,
        source="external",
        manifest_path=str(initial_library / "plugin.toml"),
        install_origin="registry",
        registry_source=registry_url,
        registry_repo_url=repo_url,
        package_sha256=dependency_package_sha256,
        installed_package_sha256=dependency_installed_package_sha256,
    )
    manager.scan(persist_discovery=False)

    preparation_started = threading.Event()
    release_preparation = threading.Event()
    errors: list[BaseException] = []

    def reporter(stage: str, _message: str, _progress: float | None) -> None:
        if stage == "stage":
            preparation_started.set()
            if not release_preparation.wait(timeout=5):
                raise TimeoutError("Timed out waiting to release plugin preparation")

    def install_consumer() -> None:
        try:
            manager.install_plugin_from_directory(
                incoming_consumer,
                progress_reporter=reporter,
                install_origin="registry",
                registry_source=registry_url,
                registry_repo_url=repo_url,
                package_sha256=consumer_package_sha256,
                dependency_package_sha256={
                    library_id: dependency_package_sha256,
                },
            )
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    install_thread = threading.Thread(target=install_consumer, daemon=True)
    install_thread.start()
    assert preparation_started.wait(timeout=5)

    manager.uninstall_plugin(library_id)
    manager.install_plugin_from_directory(replacement_library)
    release_preparation.set()
    install_thread.join(timeout=5)

    assert install_thread.is_alive() is False
    assert len(errors) == 1
    assert "approved registry package" in str(errors[0])
    assert manager.get_package(consumer_id) is None
    assert consumer_id not in config.plugins.packages
    assert not (user_root / consumer_id).exists()
    replacement_state = manager.get_package(library_id)
    assert replacement_state is not None
    assert replacement_state.manifest.version == "2.0.0"
    assert (user_root / library_id / "__init__.py").read_text(
        encoding="utf-8"
    ) == 'MARKER = "replacement"\n'


def test_sync_unload_does_not_hold_lock_while_async_shutdown_runs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = AppConfig()
    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[tmp_path],
    )
    plugin_id = "shutdown-lock-test"
    manifest = PluginManifest(
        id=plugin_id,
        name="Shutdown Lock Test",
        version="1.0.0",
        source="external",
    )
    manager._package_states[plugin_id] = PluginPackageState(
        manifest=manifest,
        enabled=True,
        trusted=True,
        loaded=True,
    )
    shutdown_completed = threading.Event()

    class ReentrantShutdownPlugin(Plugin):
        async def shutdown(self) -> None:
            import asyncio

            await asyncio.to_thread(manager.scan, persist_discovery=False)
            shutdown_completed.set()

    connection = manager.connection_store.create(plugin_id, display_name="Manual fixture", enabled=True)
    instance = ReentrantShutdownPlugin()
    instance.configure(manifest=manifest, connection=connection, context=manager.connection_store.context(connection.connection_id))
    manager._plugin_instances[connection.connection_id] = instance
    manager._instance_packages[connection.connection_id] = plugin_id

    manager.unload_plugin(plugin_id)

    assert shutdown_completed.wait(timeout=2)


def test_package_snapshot_blocks_observed_writer_until_live_state_is_copied(tmp_path):
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[tmp_path],
    )

    def state(pid):
        return PluginPackageState(
            manifest=PluginManifest(id=pid, name=pid, version="1.0.0", source="external")
        )

    manager._package_states["existing"] = state("existing")
    reading = threading.Event()
    release = threading.Event()
    attempted = threading.Event()
    acquisition = []
    results = []
    errors = []
    underlying = manager._lifecycle_write_lock

    class ObservedLock:
        def __enter__(self):
            if threading.current_thread() is writer:
                acquired = underlying.acquire(blocking=False)
                acquisition.append(acquired)
                attempted.set()
                if not acquired:
                    underlying.acquire()
            else:
                underlying.acquire()
            return self

        def __exit__(self, *args):
            underlying.release()

    class BlockingValues:
        def __iter__(self):
            reading.set()
            if not release.wait(5):
                raise TimeoutError("Package reader was not released")
            return iter(dict.values(manager._package_states))

    class BlockingStateDict(dict):
        def values(self):
            return BlockingValues()

    manager._lifecycle_write_lock = ObservedLock()
    manager._package_states = BlockingStateDict(manager._package_states)

    def read_state():
        try:
            results.append(manager.list_packages())
        except BaseException as error:
            errors.append(error)

    def write_state():
        try:
            with manager._lifecycle_write_lock:
                manager._package_states["new"] = state("new")
        except BaseException as error:
            errors.append(error)

    reader = threading.Thread(target=read_state, daemon=True)
    writer = threading.Thread(target=write_state, daemon=True)
    reader.start()
    try:
        assert reading.wait(5)
        writer.start()
        assert attempted.wait(5)
        assert acquisition == [False]
    finally:
        release.set()
        reader.join(5)
        if writer.ident is not None:
            writer.join(5)
    assert not reader.is_alive() and not writer.is_alive()
    assert errors == []
    assert [[item.manifest.plugin_id for item in row] for row in results] == [["existing"]]
    assert [item.manifest.plugin_id for item in manager.list_packages()] == ["existing", "new"]


def test_plugin_import_waits_for_explicit_connection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    incoming_dir = _write_install_test_plugin(
        tmp_path / "incoming",
        plugin_id="new-rollback-test",
        version="1.0.0",
        marker="broken",
        fail_on_import=True,
    )
    config = AppConfig()
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)

    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )

    installed = manager.install_plugin_from_directory(incoming_dir)
    assert installed.enabled is False
    assert installed.loaded is False
    assert manager.connection_store.list("new-rollback-test") == []

    manager.authorize_package(
        "new-rollback-test",
        expected_package_sha256=PluginSettings.model_validate(config.plugins.packages["new-rollback-test"]).package_sha256,
        expected_capabilities=installed.manifest.capabilities,
        expected_execution_mode=installed.manifest.execution_mode,
    )
    with pytest.raises(RuntimeError, match="new plugin failed to load"):
        manager.create_connection("new-rollback-test", display_name="Broken account", enabled=True)

    assert (user_root / "new-rollback-test").is_dir()
    assert "new-rollback-test" in config.plugins.packages
    assert manager.get_package("new-rollback-test") is not None
    assert not [plugin for plugin in manager.iter_loaded_plugins() if plugin.plugin_id == "new-rollback-test"]
    assert not list(user_root.glob(".new-rollback-test-*"))
    assert not list(tmp_path.glob(".user-plugins-new-rollback-test-*"))


def test_plugin_update_load_failure_restores_previous_install(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    existing_dir = _write_install_test_plugin(
        user_root,
        plugin_id="update-rollback-test",
        version="1.0.0",
        marker="old-version",
    )
    incoming_dir = _write_install_test_plugin(
        tmp_path / "incoming",
        plugin_id="update-rollback-test",
        version="2.0.0",
        marker="broken-version",
        fail_on_import=True,
    )
    config = AppConfig()
    config.plugins.packages["update-rollback-test"] = PluginSettings(
        trusted=True,
        source="external",
        manifest_path=str(existing_dir / "plugin.toml"),
        official=False,
    )
    existing_manifest = load_plugin_manifest(
        existing_dir / "plugin.toml",
        source="external",
    )
    update_kwargs = _configure_registry_update(
        config,
        installed_manifest=existing_manifest,
        incoming_dir=incoming_dir,
    )
    original_config = config.plugins.packages["update-rollback-test"].model_dump(mode="json")
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)

    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )
    manager.scan(persist_discovery=False)
    connection = _connect(manager, "update-rollback-test")
    manager.activate_enabled_plugins()
    assert manager.get_connection_plugin(connection.connection_id).marker == "old-version"

    with pytest.raises(RuntimeError, match="new plugin failed to load"):
        manager.install_plugin_from_directory(
            incoming_dir,
            **update_kwargs,
        )

    assert "old-version" in (existing_dir / "plugin.py").read_text(encoding="utf-8")
    assert "broken-version" not in (existing_dir / "plugin.py").read_text(encoding="utf-8")
    assert (
        config.plugins.packages["update-rollback-test"].model_dump(mode="json") == original_config
    )
    restored_state = manager.get_package("update-rollback-test")
    assert restored_state is not None
    assert restored_state.enabled is True
    assert restored_state.trusted is True
    assert restored_state.loaded is True
    assert restored_state.healthy is True
    assert restored_state.last_error is None
    assert manager.get_connection_plugin(connection.connection_id).marker == "old-version"
    assert not list(user_root.glob(".update-rollback-test-*"))
    assert not list(tmp_path.glob(".user-plugins-update-rollback-test-*"))


def test_plugin_install_destination_must_remain_inside_user_root(
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    outside_root = tmp_path / "outside"
    user_root.mkdir()
    outside_root.mkdir()
    (user_root / "linked-plugin").symlink_to(outside_root, target_is_directory=True)

    assert (
        _resolve_plugin_destination(user_root, "safe-plugin")
        == (user_root / "safe-plugin").resolve()
    )
    with pytest.raises(ValueError, match="must remain inside"):
        _resolve_plugin_destination(user_root, "../outside")
    with pytest.raises(ValueError, match="must remain inside"):
        _resolve_plugin_destination(user_root, "linked-plugin")


def test_install_plugin_from_directory_still_rejects_builtin_overwrite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_root = tmp_path / "user-plugins"
    incoming_dir = _write_install_test_plugin(
        tmp_path / "incoming",
        plugin_id="core-tools",
        version="2.0.0",
        marker="replacement",
    )
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[user_root],
    )
    manager._package_states["core-tools"] = PluginPackageState(
        manifest=PluginManifest(
            id="core-tools",
            name="Core Tools",
            version="1.0.0",
            source="builtin",
        )
    )
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: user_root)

    with pytest.raises(ValueError, match="Cannot overwrite builtin plugin"):
        manager.install_plugin_from_directory(incoming_dir)

    assert not (user_root / "core-tools").exists()


def test_uninstall_refuses_a_package_from_a_custom_scan_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    managed_root = tmp_path / "managed"
    custom_root = tmp_path / "custom"
    plugin_id = "custom-source"
    plugin_dir = _write_install_test_plugin(
        custom_root,
        plugin_id=plugin_id,
        version="1.0.0",
        marker="keep",
    )
    config = AppConfig()
    config.plugins.packages[plugin_id] = PluginSettings(
        source="external",
        manifest_path=str(plugin_dir / "plugin.toml"),
    )
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: managed_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[custom_root],
    )
    manager.scan(persist_discovery=False)

    with pytest.raises(ValueError, match="managed plugin directory"):
        manager.uninstall_plugin(plugin_id)

    assert plugin_dir.exists()
    assert manager.get_package(plugin_id) is not None
    assert plugin_id in config.plugins.packages


def test_uninstall_refuses_a_manifest_at_the_managed_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    managed_root = tmp_path / "managed"
    managed_root.mkdir()
    manifest_path = managed_root / "plugin.toml"
    manifest_path.write_text(
        '[plugin]\nprotocol_version = 2\nmin_sdk_version = "0.2.0"\nexecution_mode = "trusted_process"\nid = "root-owned"\nname = "Root Owned"\nversion = "1.0.0"\n',
        encoding="utf-8",
    )
    sentinel = managed_root / "keep.txt"
    sentinel.write_text("keep", encoding="utf-8")
    config = AppConfig()
    config.plugins.packages["root-owned"] = PluginSettings(
        source="external",
        manifest_path=str(manifest_path),
    )
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: managed_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[managed_root],
    )
    manager._package_states["root-owned"] = PluginPackageState(
        manifest=load_plugin_manifest(manifest_path, source="external")
    )

    with pytest.raises(ValueError, match="managed plugin directory"):
        manager.uninstall_plugin("root-owned")

    assert sentinel.read_text(encoding="utf-8") == "keep"
    assert manifest_path.exists()


def test_uninstall_refuses_a_symlinked_managed_package(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    managed_root = tmp_path / "managed"
    external_root = tmp_path / "external"
    plugin_id = "linked-package"
    real_dir = _write_install_test_plugin(
        external_root,
        plugin_id=plugin_id,
        version="1.0.0",
        marker="keep",
    )
    managed_root.mkdir()
    linked_dir = managed_root / plugin_id
    linked_dir.symlink_to(real_dir, target_is_directory=True)
    config = AppConfig()
    config.plugins.packages[plugin_id] = PluginSettings(
        source="external",
        manifest_path=str(linked_dir / "plugin.toml"),
    )
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: managed_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[managed_root],
    )
    manifest = load_plugin_manifest(linked_dir / "plugin.toml", source="external")
    manager._package_states[plugin_id] = PluginPackageState(manifest=manifest)

    with pytest.raises(ValueError, match="managed plugin directory"):
        manager.uninstall_plugin(plugin_id)

    assert linked_dir.is_symlink()
    assert real_dir.exists()


def test_uninstall_removes_an_exact_managed_package(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    managed_root = tmp_path / "managed"
    plugin_id = "managed-package"
    plugin_dir = _write_install_test_plugin(
        managed_root,
        plugin_id=plugin_id,
        version="1.0.0",
        marker="remove",
    )
    config = AppConfig()
    config.plugins.packages[plugin_id] = PluginSettings(
        source="external",
        manifest_path=str(plugin_dir / "plugin.toml"),
    )
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: managed_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[managed_root],
    )
    manager.scan(persist_discovery=False)

    manager.uninstall_plugin(plugin_id)

    assert not plugin_dir.exists()
    assert manager.get_package(plugin_id) is None
    assert plugin_id not in config.plugins.packages


def test_enable_rejects_a_package_that_does_not_match_persisted_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    managed_root = tmp_path / "managed"
    custom_root = tmp_path / "custom"
    plugin_id = "identity-mismatch"
    plugin_dir = _write_install_test_plugin(
        custom_root,
        plugin_id=plugin_id,
        version="1.0.0",
        marker="external",
    )
    config = AppConfig()
    config.plugins.packages[plugin_id] = PluginSettings(
        trusted=False,
        source="builtin",
        official=True,
        install_origin="registry",
        registry_source="https://example.test/registry.json",
        registry_repo_url="https://github.com/example/plugins.git",
        package_sha256=compute_package_sha256(plugin_dir),
        installed_package_sha256=compute_installed_package_sha256(plugin_dir),
    )
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr(package_files_module, "user_plugins_root", lambda: managed_root)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[custom_root],
    )
    manager.scan(persist_discovery=False)

    with pytest.raises(RuntimeError, match="source does not match"):
        manager.create_connection(plugin_id, display_name="Rejected", enabled=True)

    configured = config.plugins.packages[plugin_id]
    assert configured.source == "builtin"
    assert configured.manifest_path is None
    assert "settings" not in configured.model_dump()
    assert not [plugin for plugin in manager.iter_loaded_plugins() if plugin.plugin_id == plugin_id]
    assert plugin_dir.exists()


def test_enable_does_not_load_when_persistence_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    plugin_id = "enable-persistence-failure"
    plugin_dir = _write_install_test_plugin(
        tmp_path,
        plugin_id=plugin_id,
        version="1.0.0",
        marker="must-not-load",
    )
    config = AppConfig()
    config.plugins.packages[plugin_id] = PluginSettings(
        trusted=True,
        source="external",
        manifest_path=str(plugin_dir / "plugin.toml"),
    )
    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr("magi.plugins.manager.save_config", lambda _updates: False)
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=ToolRegistry(),
        source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[tmp_path],
    )
    manager.scan(persist_discovery=False)

    def fail_persistence(_registry):
        raise RuntimeError("Connection persistence failed")
    monkeypatch.setattr(manager.connection_store, "_write", fail_persistence)
    with pytest.raises(RuntimeError, match="Connection persistence failed"):
        manager.create_connection(plugin_id, display_name="Rejected", enabled=True)

    state = manager.get_package(plugin_id)
    assert state is not None
    assert state.enabled is False
    assert state.trusted is True
    assert manager.connection_store.list() == []
    assert not [plugin for plugin in manager.iter_loaded_plugins() if plugin.plugin_id == plugin_id]


def test_dependency_install_runner_reports_subprocess_output() -> None:
    progress_events: list[tuple[str, str, float | None]] = []

    result = _run_dependency_install_with_progress(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "sys.stdout.write('collecting\\n'); sys.stdout.flush(); "
                "sys.stderr.write('installing\\n'); sys.stderr.flush()"
            ),
        ],
        lambda stage, message, progress: progress_events.append((stage, message, progress)),
    )

    assert result.returncode == 0
    assert result.stdout.splitlines() == ["collecting", "installing"]
    assert progress_events == [
        ("dependencies", "collecting", None),
        ("dependencies", "installing", None),
    ]


def test_dependency_install_command_uses_configured_python_when_frozen(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    current_python = sys.executable
    monkeypatch.setenv(PLUGIN_DEPENDENCY_PYTHON_ENV, current_python)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        sys,
        "executable",
        "/Applications/Magi.app/Contents/Resources/sidecar-dist/magi-backend",
    )

    lock = tmp_path / "requirements.lock"
    lock.write_text(f"example-package==1.0.0 --hash=sha256:{'a' * 64}\n", encoding="utf-8")
    cmd = _build_dependency_install_command(lock, tmp_path / ".deps", quiet=False)

    assert cmd[:4] == [current_python, "-m", "pip", "install"]


def test_dependency_install_command_rejects_frozen_sidecar_without_python(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv(PLUGIN_DEPENDENCY_PYTHON_ENV, raising=False)
    monkeypatch.delenv("MAGI_BACKEND_PYTHON", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        sys,
        "executable",
        "/Applications/Magi.app/Contents/Resources/sidecar-dist/magi-backend",
    )
    monkeypatch.setattr(dependency_installation_module.shutil, "which", lambda _name: None)

    lock = tmp_path / "requirements.lock"
    lock.write_text(f"example-package==1.0.0 --hash=sha256:{'a' * 64}\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=PLUGIN_DEPENDENCY_PYTHON_ENV):
        _build_dependency_install_command(lock, tmp_path / ".deps", quiet=False)


def test_replace_plugin_directory_rolls_back_when_promotion_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "marker.txt").write_text("new", encoding="utf-8")

    dest_dir = tmp_path / "installed"
    dest_dir.mkdir()
    (dest_dir / "marker.txt").write_text("old", encoding="utf-8")

    original_replace = Path.replace
    replace_calls: list[tuple[str, str]] = []

    def flaky_replace(self: Path, target: Path) -> Path:
        replace_calls.append((str(self), str(target)))
        if len(replace_calls) == 2:
            raise OSError("promotion failed")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)

    with pytest.raises(OSError, match="promotion failed"):
        replace_plugin_directory(source_dir, dest_dir)

    assert (dest_dir / "marker.txt").read_text(encoding="utf-8") == "old"
    assert len(replace_calls) >= 2


def test_replace_plugin_directory_keeps_original_when_before_swap_fails(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "marker.txt").write_text("new", encoding="utf-8")
    dest_dir = tmp_path / "installed"
    dest_dir.mkdir()
    (dest_dir / "marker.txt").write_text("old", encoding="utf-8")
    rollback_called = False

    def fail_before_swap() -> None:
        raise RuntimeError("unload failed")

    def record_rollback() -> None:
        nonlocal rollback_called
        rollback_called = True

    with pytest.raises(RuntimeError, match="unload failed"):
        replace_plugin_directory(
            source_dir,
            dest_dir,
            before_swap=fail_before_swap,
            after_rollback=record_rollback,
        )

    assert rollback_called is True
    assert (dest_dir / "marker.txt").read_text(encoding="utf-8") == "old"


def test_replace_plugin_directory_keeps_original_when_backup_rename_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "marker.txt").write_text("new", encoding="utf-8")
    dest_dir = tmp_path / "installed"
    dest_dir.mkdir()
    (dest_dir / "marker.txt").write_text("old", encoding="utf-8")
    original_replace = Path.replace
    rollback_called = False

    def fail_backup_rename(self: Path, target: Path) -> Path:
        if self == dest_dir and "-backup-" in target.name:
            raise OSError("backup rename failed")
        return original_replace(self, target)

    def record_rollback() -> None:
        nonlocal rollback_called
        rollback_called = True

    monkeypatch.setattr(Path, "replace", fail_backup_rename)

    with pytest.raises(OSError, match="backup rename failed"):
        replace_plugin_directory(
            source_dir,
            dest_dir,
            before_swap=lambda: None,
            after_rollback=record_rollback,
        )

    assert rollback_called is True
    assert (dest_dir / "marker.txt").read_text(encoding="utf-8") == "old"


def test_filter_installable_dependencies_respects_environment_markers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    environment = dependency_installation_module.default_environment()
    environment["sys_platform"] = "darwin"
    monkeypatch.setattr(dependency_installation_module, "default_environment", lambda: environment)

    installable, skipped = _filter_installable_dependencies(
        [
            "requests>=2",
            "winrt-runtime>=2.0; sys_platform == 'win32'",
            "not a valid requirement @@@",
        ]
    )

    assert installable == ["requests>=2", "not a valid requirement @@@"]
    assert skipped == ["winrt-runtime>=2.0; sys_platform == 'win32'"]


@pytest.mark.asyncio
@pytest.mark.parametrize("teardown", ["disable", "unload"])
async def test_composed_runtime_discovers_executes_and_shuts_down_plugin_tools(
    monkeypatch, tmp_path, teardown
):
    from unittest.mock import AsyncMock
    from magi.core.tool_context import ToolExecutionContext
    from magi.agent.execution.tool_invocation_service import (
        InvocationContext,
        ToolCall,
        ToolInvocationService,
    )
    from magi.events.domain_payloads import TaskContext
    from magi.plugins.operations import PluginOperationRegistry
    from magi.plugins.operation_authorization import InstalledOperationAuthorizer

    _write_external_tool_plugin(tmp_path)
    config = AppConfig()
    config.plugins.packages["external-tool"] = PluginSettings(
        trusted=True,
        source="external",
        manifest_path=str(tmp_path / "external-tool" / "plugin.toml"),
    )
    _patch_plugin_config(monkeypatch, config)
    monkeypatch.setattr("magi.plugins.manager._resolve_search_paths", lambda: [tmp_path])
    registry = ToolRegistry()
    operations = PluginOperationRegistry(
        registry,
        get_connection=lambda connection_id: manager.connection_store.get(connection_id),
        authorize=lambda *args: authorizer(*args),
    )
    bindings = build_plugin_runtime(
        tool_registry=registry,
        operation_registrar=operations,
        request_source_schedule_refresh=lambda: None,
        source_registry=SourceRegistry(),
        instance_factory=instantiate_fixture_plugin,
    )
    manager = bindings.plugin_manager
    authorizer = InstalledOperationAuthorizer(
        get_package=manager.get_package,
        connection_store=manager.connection_store,
        get_connection_plugin=manager.get_connection_plugin,
        config_provider=lambda: config,
    )
    assert [package.manifest.plugin_id for package in manager.list_packages()] == ["external-tool"]
    assert manager.connection_store.list("external-tool") == []
    assert registry.list_tools() == []
    connection = manager.create_connection(
        "external-tool", display_name="Runtime account", enabled=True
    )
    name = f"{connection.connection_id}:external-hello"
    instance = manager.get_connection_plugin(connection.connection_id)
    shutdown = AsyncMock(wraps=instance.shutdown)
    monkeypatch.setattr(instance, "shutdown", shutdown)
    try:
        result = await ToolInvocationService(registry).invoke(
            ToolCall(name, {}),
            InvocationContext(
                "plugin",
                TaskContext("session", "turn", "task", "local_user"),
                ToolExecutionContext(agent_id="test"),
            ),
        )
        assert result.success is True
        assert result.data == {"message": "hello"}
        assert registry.list_tools() == [name]
        if teardown == "disable":
            await asyncio.to_thread(
                manager.update_connection,
                connection.connection_id,
                expected_revision=0,
                enabled=False,
            )
            await manager.drain_shutdowns("external-tool")
        else:
            await manager.unload_plugin_async("external-tool")
        assert registry.get_tool(name) is None
        assert registry.list_tools() == []
        assert manager.get_connection_plugin(connection.connection_id) is None
        shutdown.assert_awaited_once_with()
    finally:
        await manager.unload_plugin_async("external-tool")
    shutdown.assert_awaited_once_with()


@pytest.mark.parametrize("representation", ["mapping", "model"])
def test_temporal_projection_preserves_budget_payload_and_host_provenance(tmp_path, representation):
    from unittest.mock import Mock

    returned = TemporalSummarySourceFeatures(
        source_type="untrusted-source",
        total_event_count=10,
        covered_event_count=4,
        omitted_event_count=6,
        summary_lines=["Music listening was compacted for L3."],
    )
    if representation == "mapping":
        returned = returned.model_dump() | {"projection": {"rule_revision": "forged"}}
    instance = bind_fixture_plugin(Plugin(), "music", root=tmp_path, source_types=["music"])
    instance.build_temporal_summary_features = Mock(return_value=returned)
    evidence = {
        "event_id": "evt-1",
        "source": "music",
        "content": "song",
        "metadata_json": {
            "source_connection_id": instance.connection_id,
            "source_plugin_id": instance.plugin_id,
            "source_object_version": "v1",
            "source_evidence_ref": {
                "resource_id": "evidence",
                "connection_id": instance.connection_id,
                "version": "v1",
            },
        },
    }
    features = PluginProjectionService(
        iter_loaded_plugins=lambda: [instance]
    ).build_temporal_summary_features(
        events=[evidence],
        summary_category="day",
        period_start=1.0,
        period_end=2.0,
        feature_budgets={
            "music": {
                "source_type": "music",
                "total_event_count": 10,
                "available_event_count": 4,
                "selected_event_count": 1,
                "omitted_event_count": 6,
            }
        },
    )
    instance.build_temporal_summary_features.assert_called_once()
    supplied = instance.build_temporal_summary_features.call_args.kwargs
    assert supplied["events"] == [evidence]
    assert {
        key: supplied[key]
        for key in ["source_type", "summary_category", "period_start", "period_end"]
    } == {"source_type": "music", "summary_category": "day", "period_start": 1.0, "period_end": 2.0}
    assert supplied["budget"].model_dump(
        include={
            "source_type",
            "total_event_count",
            "available_event_count",
            "selected_event_count",
            "omitted_event_count",
        }
    ) == {
        "source_type": "music",
        "total_event_count": 10,
        "available_event_count": 4,
        "selected_event_count": 1,
        "omitted_event_count": 6,
    }
    assert set(features) == {f"{instance.connection_id}:music"}
    actual = features[f"{instance.connection_id}:music"]
    assert {
        key: actual[key]
        for key in [
            "source_type",
            "total_event_count",
            "covered_event_count",
            "omitted_event_count",
            "summary_lines",
        ]
    } == {
        "source_type": "music",
        "total_event_count": 10,
        "covered_event_count": 4,
        "omitted_event_count": 6,
        "summary_lines": ["Music listening was compacted for L3."],
    }
    assert actual["projection"] == {
        "plugin_id": "music",
        "connection_id": instance.connection_id,
        "rule_revision": "1.0.0",
        "evidence": [
            {"event_id": "evt-1", "reference": evidence["metadata_json"]["source_evidence_ref"]}
        ],
    }


@pytest.mark.asyncio
async def test_core_tools_unload_cleans_exact_registered_instances_after_removal(monkeypatch) -> None:
    from unittest.mock import AsyncMock
    from magi.tools.builtin.bash_tool import BashTool
    from magi.tools.builtin.powershell_tool import PowerShellTool
    from magi.tools.builtin._platform import native_shell_tool_name

    config = AppConfig()
    config.plugins.packages["core-tools"] = PluginSettings(trusted=True, source="builtin")
    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    monkeypatch.setattr("magi.plugins.manager.save_config", lambda updates: _apply_updates(config, updates) or True)
    registry = ToolRegistry()
    manager = PluginManager(
        instance_factory=instantiate_fixture_plugin,
        tool_registry=registry, source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None,
        search_paths=[Path(__file__).resolve().parents[3] / "plugins"],
    )
    manager.scan(persist_discovery=False)
    manager.activate_enabled_plugins()
    name = native_shell_tool_name()
    original = registry.get_tool(name)
    cleanup = AsyncMock()
    monkeypatch.setattr(original, "clear_user_content", cleanup)
    manager.unload_plugin("core-tools")
    assert registry.get_tool(name) is None

    replacement_class = PowerShellTool if name == "powershell" else BashTool
    replacement = replacement_class()
    replacement_cleanup = AsyncMock()
    monkeypatch.setattr(replacement, "clear_user_content", replacement_cleanup)
    dispose = registry.register(replacement_class, tool_instance=replacement, owner_id="replacement")
    try:
        await manager.drain_shutdowns("core-tools")
        cleanup.assert_awaited_once_with()
        replacement_cleanup.assert_not_awaited()
        assert registry.get_tool(name) is replacement
    finally:
        dispose()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_tool_cleanup_failure_blocks_plugin_replacement(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    manager = PluginManager(
        tool_registry=ToolRegistry(), source_registry=SourceRegistry(),
        request_source_schedule_refresh=lambda: None, search_paths=[],
    )
    instance = Plugin()
    shutdown = AsyncMock()
    monkeypatch.setattr(instance, "shutdown", shutdown)
    tool = SimpleNamespace(clear_user_content=AsyncMock(side_effect=RuntimeError("process cleanup failed")))
    manager._fire_plugin_shutdown("core-tools", "core-connection", instance, owned_tools=(tool,))

    with pytest.raises(RuntimeError, match="replacement is blocked"):
        await manager.drain_shutdowns("core-tools")
    with pytest.raises(RuntimeError, match="process cleanup failed"):
        manager._require_no_pending_shutdown("core-tools")
    shutdown.assert_not_awaited()
    assert "core-connection" in manager._pending_plugin_shutdowns

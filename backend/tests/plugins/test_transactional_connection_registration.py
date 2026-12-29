"""Connection ownership, transactional registration, and drained lifecycle behavior."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
import pytest

from magi.config.models import AppConfig
from magi_plugin_sdk.hooks import HookEventType
from magi.hooks.registry import HookRegistry
from magi.plugins.contribution_registration import PluginContributionRegistrar
from magi.plugins.connections import PluginConnectionStore
from magi.plugins.discovery import load_plugin_manifest
from magi.plugins.history_importers import HistoryImporterRegistry
from magi.plugins.manager import PluginManager
from magi.plugins.operations import PluginOperationRegistry
from magi.plugins.sources import SourceRegistry
from magi.tools.registry import ToolRegistry
from magi.utils.runtime import RuntimePaths
from magi_plugin_sdk import Plugin, PluginManifest, PluginPackageState
from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.history_imports import HistoryImporterSpec
from magi_plugin_sdk.runtime import PluginConnection
from magi_plugin_sdk.sources import SourceSpec
from magi_plugin_sdk.tools import Tool, ToolResult, ToolSchema


class SampleTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(
            name="sample",
            description="Sample read",
            category="test",
            effect_class="read_only",
            effect_replay_policy="read_only",
        )

    async def execute(self, parameters, context):
        return ToolResult(success=True, data={"ok": True})


class SamplePlugin(Plugin):
    def get_tools(self):
        return [SampleTool]

    def get_operations(self):
        return []

    def get_providers(self):
        return []


def manifest(plugin_id="a", kinds=("tool",), **kwargs):
    return PluginManifest(
        id=plugin_id,
        name=plugin_id,
        version="1.0.0",
        contribution_types=list(kinds),
        source="external",
        **kwargs,
    )


def configured(tmp_path, plugin_id="a", connection_id="a-one", kinds=("tool",), plugin=None):
    package = manifest(plugin_id, kinds)
    connection = PluginConnection(
        connection_id=connection_id, plugin_id=plugin_id, display_name=connection_id, enabled=True
    )
    context = PluginContext(
        connection=connection,
        state_dir=tmp_path / connection_id / "state",
        resources_dir=tmp_path / connection_id / "resources",
        credentials=SimpleNamespace(),
    )
    instance = plugin or SamplePlugin()
    instance.configure(manifest=package, connection=connection, context=context)
    return package, instance


def registrar(hooks=None, **kwargs):
    tools, sources = ToolRegistry(), SourceRegistry()
    operations = PluginOperationRegistry(tools, get_connection=lambda _: None)
    return (
        PluginContributionRegistrar(
            tool_registry=tools,
            source_registry=sources,
            hook_registry_provider=lambda: hooks,
            operation_registrar=operations,
            **kwargs,
        ),
        tools,
        sources,
    )


def register(reg, package, plugin):
    return reg.register(
        plugin_id=package.plugin_id,
        connection_id=plugin.connection_id,
        manifest=package,
        plugin_instance=plugin,
    )


def test_tool_collision_does_not_overwrite_owner_or_remove_replacement():
    tools = ToolRegistry()
    old = tools.register(SampleTool, owner_id="a")
    original = tools.get_tool("sample")
    with pytest.raises(ValueError, match="already registered"):
        tools.register(SampleTool, owner_id="b")
    assert tools.get_tool("sample") is original
    assert tools.unregister("sample", owner_id="b") is False
    assert tools.unregister("sample") is False
    old()
    tools.register(SampleTool, owner_id="b")
    replacement = tools.get_tool("sample")
    old()
    assert tools.get_tool("sample") is replacement
    assert tools.list_tools(category="test") == ["sample"]


def test_source_collision_and_stale_disposer_are_owner_safe():
    sources = SourceRegistry()
    original = object()
    old = sources.register("a", "same", original, SourceSpec("same", "Same"))
    with pytest.raises(ValueError, match="already registered"):
        sources.register("b", "same", object(), SourceSpec("same", "Same"))
    assert sources.unregister("same", plugin_id="b") is False
    assert sources.get_source("same") is original
    old()
    replacement = object()
    sources.register("b", "same", replacement, SourceSpec("same", "Same"))
    old()
    assert sources.get_source("same") is replacement


def test_history_importer_disposer_cannot_remove_replacement():
    registry = HistoryImporterRegistry()
    spec = HistoryImporterSpec(
        importer_id="history",
        display_name="History",
        accepted_extensions=[".json"],
        format_version="1",
    )
    importer = SimpleNamespace(parse=lambda paths: None)
    old = registry.register(plugin_id="a", importer_id="history", importer=importer, spec=spec)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(plugin_id="a", importer_id="history", importer=importer, spec=spec)
    old()
    replacement = SimpleNamespace(parse=lambda paths: None)
    registry.register(plugin_id="a", importer_id="history", importer=replacement, spec=spec)
    old()
    assert registry.get("a", "history").importer is replacement


def test_connections_share_local_tool_names_without_collision(tmp_path):
    reg, tools, _ = registrar()
    first, a = configured(tmp_path)
    second, b = configured(tmp_path, connection_id="a-two")
    register(reg, first, a)
    register(reg, second, b)
    assert set(tools.registered_names()) == {"a-one:sample", "a-two:sample"}
    reg.unregister("a-one")
    assert set(tools.registered_names()) == {"a-two:sample"}
    with pytest.raises(ValueError, match="already registered"):
        register(reg, second, b)
    assert set(tools.registered_names()) == {"a-two:sample"}


@pytest.mark.parametrize("kinds", [(), ("tool", "source")])
def test_declaration_mismatch_publishes_nothing(tmp_path, kinds):
    reg, tools, sources = registrar()
    package, plugin = configured(tmp_path, kinds=kinds)
    with pytest.raises(ValueError, match="declaration mismatch"):
        register(reg, package, plugin)
    assert tools.registered_names() == ()
    assert sources.list_specs() == []


@pytest.mark.parametrize("unknown", ["invalid", "Stop", "PreCompact", "Notification"])
def test_late_hook_failure_rolls_back_all_contributions(tmp_path, unknown):
    class LatePlugin(SamplePlugin):
        def get_sources(self):
            return [("source", object(), SourceSpec("source", "Source"))]

        def get_hooks(self):
            async def good(context):
                return None

            return [(next(iter(HookEventType)).value, good, None), (unknown, good, None)]

    hooks = HookRegistry()
    reg, tools, sources = registrar(hooks=hooks)
    stable, stable_plugin = configured(tmp_path, plugin_id="b", connection_id="b-one")
    register(reg, stable, stable_plugin)
    package, plugin = configured(tmp_path, kinds=("tool", "source", "hook"), plugin=LatePlugin())
    with pytest.raises(ValueError):
        register(reg, package, plugin)
    assert set(tools.registered_names()) == {"b-one:sample"}
    assert sources.list_specs() == []
    assert hooks.total() == 0
    reg.unregister("a-one")
    assert set(tools.registered_names()) == {"b-one:sample"}


def test_get_hooks_error_propagates_without_registration(tmp_path):
    class Broken(SamplePlugin):
        def get_hooks(self):
            raise RuntimeError("Broken hook declaration")

    reg, tools, _ = registrar()
    package, plugin = configured(tmp_path, plugin=Broken())
    with pytest.raises(RuntimeError, match="Broken hook"):
        register(reg, package, plugin)
    assert tools.registered_names() == ()


def test_declared_skill_requires_a_usable_registrar(tmp_path):
    class SkillPlugin(SamplePlugin):
        def get_skills(self):
            return [("demo", tmp_path)]

    reg, tools, _ = registrar()
    package, plugin = configured(tmp_path, kinds=("tool", "skill"), plugin=SkillPlugin())
    with pytest.raises(RuntimeError, match="skill registry is unavailable"):
        register(reg, package, plugin)
    assert tools.registered_names() == ()


def make_manager(tmp_path, monkeypatch, plugin_type=SamplePlugin):
    config = AppConfig()
    monkeypatch.setattr("magi.plugins.manager.get_config", lambda: config)
    tools, sources, instances = ToolRegistry(), SourceRegistry(), []

    def factory(package, connection, context):
        instance = plugin_type()
        instance.configure(manifest=package, connection=connection, context=context)
        instances.append(instance)
        return instance

    store = PluginConnectionStore(
        runtime_paths=RuntimePaths(base_dir=tmp_path),
        require_package=lambda _: None,
        authorize_enable=lambda _: None,
    )
    manager = PluginManager(
        tool_registry=tools,
        source_registry=sources,
        search_paths=[],
        request_source_schedule_refresh=lambda: None,
        connection_store=store,
        instance_factory=factory,
    )
    manager._package_states["a"] = PluginPackageState(
        manifest=manifest(), trusted=True, enabled=True
    )
    connection = store.create("a", display_name="One", enabled=True)
    return manager, connection, tools, instances


@pytest.mark.asyncio
@pytest.mark.parametrize("startup_fails", [False, True])
async def test_async_reload_waits_for_pending_shutdown(tmp_path, monkeypatch, startup_fails):
    entered, release = asyncio.Event(), asyncio.Event()

    class Slow(SamplePlugin):
        fail_first = startup_fails

        def get_hooks(self):
            if self.fail_first:
                Slow.fail_first = False
                raise ValueError("Late startup failure")
            return super().get_hooks()

        async def shutdown(self):
            entered.set()
            await release.wait()

    manager, connection, tools, instances = make_manager(tmp_path, monkeypatch, Slow)
    if startup_fails:
        with pytest.raises(ValueError, match="Late startup failure"):
            manager.load_connection(connection.connection_id)
    else:
        manager.load_connection(connection.connection_id)
    old = instances[0]
    reloading = asyncio.create_task(manager.reload_connection_async(connection.connection_id))
    await asyncio.wait_for(entered.wait(), 2)
    assert tools.registered_names() == ()
    assert len(instances) == 1
    with pytest.raises(RuntimeError, match="shutdown is pending"):
        manager.load_connection(connection.connection_id)
    release.set()
    replacement = await reloading
    assert replacement is not old
    assert len(instances) == 2
    await manager.shutdown()


@pytest.mark.asyncio
async def test_failed_shutdown_blocks_replacement(tmp_path, monkeypatch):
    class BrokenShutdown(SamplePlugin):
        async def shutdown(self):
            raise ValueError("Shutdown failed")

    manager, connection, _, instances = make_manager(tmp_path, monkeypatch, BrokenShutdown)
    manager.load_connection(connection.connection_id)
    manager.unload_connection(connection.connection_id)
    with pytest.raises(RuntimeError, match="replacement is blocked"):
        await manager.drain_shutdowns()
    with pytest.raises(ValueError, match="Shutdown failed"):
        manager.load_connection(connection.connection_id)
    assert len(instances) == 1


@pytest.mark.asyncio
async def test_package_activation_and_unload_preserve_other_connection(tmp_path, monkeypatch):
    manager, first, tools, _ = make_manager(tmp_path, monkeypatch)
    second = manager.connection_store.create("a", display_name="Two", enabled=True)
    manager.load_plugin("a")
    assert len(manager.iter_loaded_plugins()) == 2
    assert manager.get_connection_plugin(first.connection_id) is not manager.get_connection_plugin(
        second.connection_id
    )
    assert set(tools.registered_names()) == {f"{first.connection_id}:sample", f"{second.connection_id}:sample"}
    await manager.unload_connection_async(first.connection_id)
    assert manager.iter_loaded_plugins() == [manager.get_connection_plugin(second.connection_id)]
    assert set(tools.registered_names()) == {f"{second.connection_id}:sample"}
    await manager.shutdown()


def test_no_settings_to_connection_migration(tmp_path, monkeypatch):
    manager, first, tools, instances = make_manager(tmp_path, monkeypatch)
    manager.connection_store.disconnect(first.connection_id, expected_revision=0)
    manager.get_package("a").current_settings = {"account": "legacy"}
    manager.load_plugin("a")
    assert manager.connection_store.list() == []
    assert instances == []
    assert tools.registered_names() == ()


@pytest.mark.parametrize(
    "sdk,protocol,error",
    [
        ("0.3.0", 2, "requires SDK"),
        ("0.10.0", 2, "requires SDK"),
        ("0.02.0", 2, "canonical MAJOR.MINOR.PATCH"),
        ("0.2.0", 1, "Unsupported plugin protocol"),
        ("0.2.0", True, "Unsupported plugin protocol"),
    ],
)
def test_runtime_version_rejected_before_instantiation(tmp_path, monkeypatch, sdk, protocol, error):
    manager, connection, _, instances = make_manager(tmp_path, monkeypatch)
    state = manager.get_package("a")
    state.manifest = state.manifest.model_copy(
        update={"min_sdk_version": sdk, "protocol_version": protocol}
    )
    with pytest.raises(ValueError, match=error):
        manager.load_connection(connection.connection_id)
    assert instances == []


@pytest.mark.parametrize("missing", ["protocol_version", "min_sdk_version"])
def test_disk_manifest_requires_explicit_runtime_contract(tmp_path, missing):
    fields = {"protocol_version": "2", "min_sdk_version": '"0.2.0"'}
    fields.pop(missing)
    path = tmp_path / "plugin.toml"
    path.write_text(
        '[plugin]\nid="sample"\nname="Sample"\nversion="1.0.0"\n'
        + "\n".join(f"{key}={value}" for key, value in fields.items())
    )
    with pytest.raises(ValueError, match=missing):
        load_plugin_manifest(path, source="external")


def test_disk_manifest_cannot_claim_builtin_origin(tmp_path):
    path = tmp_path / "plugin.toml"
    path.write_text(
        '[plugin]\nid="sample"\nname="Sample"\nversion="1.0.0"\n'
        'protocol_version=2\nmin_sdk_version="0.2.0"\nsource="builtin"\n'
    )
    assert load_plugin_manifest(path, source="external").source == "external"


def test_source_lookup_requires_connection_when_ambiguous():
    sources = SourceRegistry()
    for connection_id in ("one", "two"):
        source_id = f"{connection_id}:source"
        sources.register(
            "a",
            source_id,
            object(),
            SourceSpec(
                source_id,
                "Source",
                metadata={
                    "source_type": "stable-source",
                    "connection_id": connection_id,
                },
            ),
        )
    with pytest.raises(ValueError, match="unambiguous connection"):
        sources.resolve_source("stable-source")
    assert sources.resolve_source("stable-source", connection_id="two")[1] == "two:source"
    assert {item.connection_id for item in sources.snapshot_user_content_clear_targets()} == {
        "one",
        "two",
    }


@pytest.mark.asyncio
async def test_worker_reload_drains_on_original_runtime_loop(tmp_path, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()
    loops = []
    runtime_loop = asyncio.get_running_loop()

    class Slow(SamplePlugin):
        async def shutdown(self):
            loops.append(asyncio.get_running_loop())
            entered.set()
            await release.wait()

    manager, connection, _, instances = make_manager(tmp_path, monkeypatch, Slow)
    manager.load_connection(connection.connection_id)
    replacement = asyncio.create_task(asyncio.to_thread(manager.reload_plugin, "a"))
    await asyncio.wait_for(entered.wait(), 2)
    assert len(instances) == 1
    release.set()
    await asyncio.wait_for(replacement, 2)
    assert len(instances) == 2
    assert loops == [runtime_loop]
    await manager.shutdown()


@pytest.mark.asyncio
async def test_cancelled_drain_retains_shutdown_and_blocks_load(tmp_path, monkeypatch):
    entered, release = asyncio.Event(), asyncio.Event()

    class Slow(SamplePlugin):
        async def shutdown(self):
            entered.set()
            await release.wait()

    manager, connection, _, _ = make_manager(tmp_path, monkeypatch, Slow)
    manager.load_connection(connection.connection_id)
    manager.unload_connection(connection.connection_id)
    draining = asyncio.create_task(manager.drain_shutdowns())
    await asyncio.wait_for(entered.wait(), 2)
    draining.cancel()
    with pytest.raises(asyncio.CancelledError):
        await draining
    with pytest.raises(RuntimeError, match="shutdown is pending"):
        manager.load_connection(connection.connection_id)
    release.set()
    await manager.drain_shutdowns()
    manager.load_connection(connection.connection_id)
    await manager.shutdown()


@pytest.mark.asyncio
async def test_package_swap_waits_for_shutdown_before_touching_files(tmp_path, monkeypatch):
    from magi.plugins import package_publication

    entered, release = asyncio.Event(), asyncio.Event()

    class Slow(SamplePlugin):
        async def shutdown(self):
            entered.set()
            await release.wait()

    manager, connection, _, instances = make_manager(tmp_path, monkeypatch, Slow)
    manager.load_connection(connection.connection_id)
    swaps = []

    def swap(self, plan, **kwargs):
        assert release.is_set()
        assert self.get_connection_plugin(connection.connection_id) is None
        swaps.append(plan.plugin_id)
        return (SimpleNamespace(plugin_id=plan.plugin_id), None)

    monkeypatch.setattr(package_publication, "commit_staged_plugin_package", swap)
    swapping = asyncio.create_task(
        asyncio.to_thread(manager._commit_staged_plugin_package, SimpleNamespace(plugin_id="a"))
    )
    await asyncio.wait_for(entered.wait(), 2)
    assert swaps == []
    release.set()
    await asyncio.wait_for(swapping, 2)
    assert swaps == ["a"]
    assert len(instances) == 2
    await manager.shutdown()


@pytest.mark.asyncio
async def test_clear_and_disconnect_callbacks_are_drained_and_connection_scoped(
    tmp_path, monkeypatch
):
    events = []

    class Recording(SamplePlugin):
        async def shutdown(self):
            events.append(("shutdown", id(self)))

    manager, connection, _, instances = make_manager(tmp_path, monkeypatch, Recording)
    original = manager.load_connection(connection.connection_id)

    async def clear(bound_connection, instance, context):
        assert bound_connection.connection_id == connection.connection_id
        assert context.connection == bound_connection
        assert manager.get_connection_plugin(connection.connection_id) is None
        assert ("shutdown", id(original)) in events
        assert instance is not original
        events.append(("clear", id(instance)))

    manager._content_clearer = clear
    updated = await asyncio.to_thread(
        manager.clear_connection_content, connection.connection_id, expected_revision=0
    )
    assert updated.revision == 1
    assert len(instances) == 3
    assert ("clear", id(instances[1])) in events
    assert ("shutdown", id(instances[1])) in events

    async def disconnect(bound_connection):
        assert bound_connection.connection_id == connection.connection_id
        events.append(("disconnect", bound_connection.connection_id))

    manager._connection_disconnector = disconnect
    await asyncio.to_thread(
        manager.disconnect_connection, connection.connection_id, expected_revision=1
    )
    assert manager.connection_store.list() == []
    assert manager.iter_loaded_plugins() == []
    assert events[-2] == ("shutdown", id(instances[2]))
    assert events[-1] == ("disconnect", connection.connection_id)


def test_uninstall_requires_explicit_connection_disconnect(tmp_path, monkeypatch):
    manager, _, _, _ = make_manager(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="Disconnect plugin connections"):
        manager.uninstall_plugin("a")


def test_failed_rename_cannot_mutate_a_live_tool_or_the_replacement():
    tools = ToolRegistry()
    tool = SampleTool()
    previous = tools.register(SampleTool, tool_instance=tool, registered_name="pkg:read")
    active = tools.registration_guard(tool)
    exported = tools.exported_tool_name("pkg:read")
    assert tools.get_tool(exported) is tool
    with pytest.raises(ValueError, match="already registered"):
        tools.register(SampleTool, tool_instance=tool, registered_name="pkg:other")
    assert active()
    assert tool.get_schema().name == "pkg:read"
    previous()
    assert not active()
    assert tools.get_tool(exported) is None
    current = tools.register(SampleTool, tool_instance=tool, registered_name="pkg:read")
    previous()
    assert not active() and tools.registration_guard(tool)()
    assert tools.get_tool(exported) is None
    assert tools.exported_tool_name("pkg:read") == exported
    assert tools.get_tool(exported) is tool
    current()


def test_skill_contribution_is_unique_even_when_metadata_is_reused(tmp_path):
    from magi.skills.schema import SkillMetadata

    tools = ToolRegistry()
    skill = SkillMetadata(name="pkg:inspect", description="A test skill", directory=tmp_path)
    dispose = tools.register_skill(skill)
    exported = tools.exported_tool_name(skill.name, skill=True)
    dispose()
    assert tools.resolve_tool_name(exported) == exported
    replacement = tools.register_skill(skill)
    assert tools.exported_tool_name(skill.name, skill=True) == exported
    dispose()
    assert tools.get_skill_metadata(skill.name) is skill
    assert tools.resolve_tool_name(exported) == "skill_pkg:inspect"
    replacement()
    assert tools.resolve_tool_name(exported) == exported


def test_registered_names_have_no_implicit_shortcuts():
    from magi.tools.builtin.ask_user_question_tool import AskUserQuestionTool

    tools = ToolRegistry()
    tools.register(AskUserQuestionTool)
    assert tools.get_tool("ask_user_question") is not None
    assert tools.get_tool("ask") is None
    tools.register(SampleTool, registered_name="ask")
    assert type(tools.get_tool("ask")) is SampleTool

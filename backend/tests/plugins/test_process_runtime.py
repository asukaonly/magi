"""Real-worker conformance for the external plugin boundary."""

import asyncio
from dataclasses import dataclass
import io
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import time

import pytest

from magi_plugin_sdk.context import PluginContext
from magi_plugin_sdk.contracts import PluginManifest
from magi_plugin_sdk.runtime import CapabilityGrant, InvocationIdentity, PluginConnection, SourceChangeBatch
from magi_plugin_sdk.sources import (
    ActivityFacet, SourceActivity, SourceIngestionMetadata, SourceNarration, SourceOutput, SourceSyncContext,
)
from magi_plugin_sdk.tools import ToolExecutionContext
from magi_plugin_sdk.transport import ProtocolError, decode, encode, pack, read_frame
from magi.plugins.process_broker import CapabilityBroker
from magi.plugins.process_confinement import ConfinementUnavailable, plan_confinement
from magi.plugins.process_runtime import (
    ProcessLimits,
    PluginProcessError,
    ProcessPluginProxy,
    PluginProcessTimeout,
    PluginPermissionError,
)

def process_tool_context(connection, *, principal, task_id=None, progress=None):
    return ToolExecutionContext(
        agent_id="worker-agent", task_id=task_id, progress=progress,
        invocation=InvocationIdentity(
            invocation_id="worker-test", connection_id=connection.connection_id, plugin_id=connection.plugin_id,
            task_id=task_id, principal_id=principal, trigger="model",
        ),
    )


PLUGIN = """
import asyncio, os, sys, time
from magi_plugin_sdk import Plugin
from magi_plugin_sdk.sources import Source, SourceSpec
from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch
from magi_plugin_sdk.tools import Tool, ToolSchema, ToolResult
from magi_plugin_sdk.worker import get_host
os.environ["MAGI_TEST_CHILD_IMPORT"] = "only-child"
print("plugin stdout must not corrupt protocol")
os.write(1, b"native stdout must not corrupt protocol\\n")
class Source(Source):
    source_type = "process_test"
    supports_pull_sync = True
    async def collect_items(self, context):
        if context.limit == 97:
            raise PermissionError(1, "Operation not permitted", "/protected/History")
        return SourceChangeBatch(changes=[SourceChange(object_id="item", version="1", payload={"pid":os.getpid(), "connection_id":context.connection_id, "path":str(context.runtime_paths.plugin_cache_dir("another-package"))})], next_cursor="next")
    async def build_output(self, item):
        raise NotImplementedError("Fixture does not normalize")
class EchoTool(Tool):
    def _init_schema(self):
        self.schema=ToolSchema(name="process_echo", description="Echo", category="test", parameters=[])
    async def execute(self, parameters, context):
        value = await get_host().call("test.echo", parameters.get("resource", "allowed"), {"agent":context.agent_id})
        return ToolResult(success=True, data=value, model_text="Echo received.")
class TestPlugin(Plugin):
    def get_plugin_ingress_registrations(self, *, runtime_paths):
        from magi_plugin_sdk.ingress import PluginIngressHandlerRegistration
        return [PluginIngressHandlerRegistration("process-test", "fact.v1", self, replay_safe=True)]
    async def handle_event(self, event, payload):
        (self.context.state_dir / "received-event").write_text(str(event.event_id) + ":" + payload["value"])
    def configure(self, **kwargs):
        super().configure(**kwargs)
        self.context.credentials.set("boot", "worker-value")
        self.boot_secret = self.context.credentials.get("boot")
    def get_sources(self):
        return [("process_test", Source(), SourceSpec(source_id="process_test", display_name="Test", description="Test", domain="timeline"))]
    def get_tools(self):
        return [EchoTool]
    def read_settings_resource(self, resource_name):
        if resource_name == "inherited-files":
            import stat
            files=[]
            for fd in range(3,128):
                try:
                    if stat.S_ISREG(os.fstat(fd).st_mode): files.append(fd)
                except OSError: pass
            return files
        if resource_name == "crash": os._exit(17)
        if resource_name == "huge": return "x" * (5*1024*1024)
        if resource_name in ("block", "hold-gil"):
            (self.context.state_dir / "blocked").write_text("ready")
            if resource_name == "hold-gil":
                import ctypes
                ctypes.PyDLL(None).sleep(60)
            else: time.sleep(60)
        if resource_name == "dependency":
            import worker_private_dep
            return worker_private_dep.VALUE
        if resource_name == "host-import":
            try: import magi
            except ImportError: return False
            return True
        return {"pid":os.getpid(), "boot":self.boot_secret, "env":os.environ.get("MAGI_TEST_SECRET"), "paths":sys.path}
    async def start_settings_action(self, action_id, **kwargs):
        if action_id == "slow": await asyncio.sleep(60)
        if action_id == "ignore":
            try: await asyncio.sleep(60)
            except asyncio.CancelledError: await asyncio.sleep(60)
        if action_id == "credential":
            self.context.credentials.delete("boot")
            return {"value":self.context.credentials.get("boot")}
        return {"status":"succeeded"}
"""


class Credentials:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def delete(self, key):
        self.values.pop(key, None)


@pytest.fixture
def plugin_setup(tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    (package / "plugin.py").write_text(PLUGIN)
    deps = package / ".deps"
    deps.mkdir()
    (deps / "worker_private_dep.py").write_text('VALUE = "child-only dependency"')
    manifest = PluginManifest(
        id="process-test",
        name="Process test",
        version="0.2.0",
        entry_class="TestPlugin",
        plugin_dir=str(package),
        manifest_path=str(package / "plugin.toml"),
        execution_mode="trusted_process",
    )
    connection = PluginConnection(
        connection_id="connection-a",
        plugin_id=manifest.plugin_id,
        display_name="Test",
        enabled=True,
    )
    context = PluginContext(connection, tmp_path / "state", tmp_path / "resources", Credentials())
    return manifest, connection, context


@pytest.fixture
def proxy(plugin_setup, monkeypatch):
    monkeypatch.setenv("MAGI_TEST_SECRET", "must-not-leak")
    instance = ProcessPluginProxy(*plugin_setup)
    yield instance
    instance._terminate()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS application registration")
async def test_native_plugin_stays_background_only_and_collects_items(plugin_setup):
    manifest, connection, _ = plugin_setup
    Path(manifest.plugin_dir, "plugin.py").write_text('''
import ctypes
appkit = ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
appkit.NSApplicationLoad.argtypes = []
appkit.NSApplicationLoad.restype = ctypes.c_bool
assert appkit.NSApplicationLoad()
''' + PLUGIN)
    instance = ProcessPluginProxy(*plugin_setup)
    try:
        pid = instance.read_settings_resource("info")["pid"]
        info = subprocess.check_output(
            ["/usr/bin/lsappinfo", "info", f"#{pid}"], text=True, timeout=5,
        )
        assert 'type="BackgroundOnly"' in info
        _, source, _ = instance.get_sources()[0]
        result = await source.collect_items(SourceSyncContext(
            connection_id=connection.connection_id, source_type="process_test",
            manual=True, last_cursor=None, last_success_at=None, limit=10,
            runtime_paths=object(),
        ))
        assert result.changes[0].payload["pid"] == pid
        assert result.next_cursor == "next"
    finally:
        await instance.shutdown()


@pytest.mark.asyncio
async def test_worker_home_is_defined_for_both_native_path_conventions(plugin_setup):
    manifest, _connection, _context = plugin_setup
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + '''
from pathlib import Path
class EchoTool(EchoTool):
    async def execute(self, parameters, context):
        return ToolResult(success=True, data={"home":str(Path.home()), "profile":os.environ["USERPROFILE"]})
''')
    instance = ProcessPluginProxy(*plugin_setup)
    try:
        tool = instance.get_tools()[0]()
        with pytest.raises(PermissionError, match="original host identity"):
            await tool.execute({}, ToolExecutionContext(agent_id="test"))
        wrong = _connection.model_copy(update={"connection_id": "other"})
        with pytest.raises(PermissionError, match="original host identity"):
            await tool.execute({}, process_tool_context(wrong, principal="test"))
        result = await tool.execute({}, process_tool_context(_connection, principal="test"))
        assert Path(result.data["home"]) == Path.home()
        assert Path(result.data["profile"]) == Path.home()
    finally:
        await instance.shutdown()


@pytest.mark.asyncio
async def test_replay_safe_ingress_registration_crosses_real_worker(proxy, plugin_setup):
    from magi.runtime_trace.contracts import PluginIngressEventRecord

    entries = await asyncio.to_thread(proxy.get_plugin_ingress_registrations, runtime_paths=None)
    assert len(entries) == 1 and entries[0].replay_safe is True
    assert (entries[0].plugin_target, entries[0].event_type) == ("process-test", "fact.v1")
    record = PluginIngressEventRecord(connection_id=plugin_setup[1].connection_id, connection_epoch="test", event_id=42, source_kind="background_delivery", producer="device", plugin_target="process-test", event_type="fact.v1", occurred_at_ms=1)
    await entries[0].handler.handle_event(record, {"value": "hello"})
    await entries[0].handler.handle_event(record, {"value": "hello"})
    assert (plugin_setup[2].state_dir / "received-event").read_text() == "42:hello"


@pytest.mark.skipif(os.name == "nt", reason="Unix process-family ownership")
@pytest.mark.parametrize("fault", ["block", "hold-gil"])
def test_owner_death_reaps_blocked_plugin_and_preserves_generation_lease(tmp_path, fault):
    import json
    from magi.utils.worker_instance import WorkerInstance

    root = tmp_path / "family"
    root.mkdir()
    script = '''
import json,os,runpy,sys,threading,time
from pathlib import Path
from magi.utils.worker_instance import WorkerInstance
from magi.plugins.process_runtime import ProcessPluginProxy
root=Path(sys.argv[1])
fixture=runpy.run_path(sys.argv[2])
with WorkerInstance(root / "data"):
    proxy=ProcessPluginProxy(*fixture["plugin_setup"].__wrapped__(root),python_executable=sys.executable)
    assert proxy.read_settings_resource("inherited-files") == []
    (root/"pids.json").write_text(json.dumps({"owner":proxy.diagnostics["pid"],"worker":proxy.read_settings_resource("info")["pid"]}))
    threading.Thread(target=lambda:proxy.read_settings_resource(sys.argv[3]),daemon=True).start()
    while True:time.sleep(1)
'''
    host = subprocess.Popen(
        [sys.executable, "-c", script, str(root), str(Path(__file__).resolve()), fault],
        start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    pids = None

    def wait_until(predicate):
        deadline = time.monotonic() + 10
        while not predicate():
            assert time.monotonic() < deadline, "Plugin family did not settle"
            time.sleep(0.02)

    def dead(pid):
        status = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
        return not status or status.startswith("Z")

    try:
        wait_until(lambda: (root / "state/blocked").exists())
        pids = json.loads((root / "pids.json").read_text())
        # Delay the independent owner to prove replacement cannot overlap cleanup.
        os.kill(pids["owner"], signal.SIGSTOP)
        os.killpg(host.pid, signal.SIGKILL)
        host.wait(timeout=5)
        with pytest.raises(RuntimeError, match="already owns"):
            with WorkerInstance(root / "data"):
                pass
        os.kill(pids["owner"], signal.SIGCONT)
        wait_until(lambda: all(dead(pid) for pid in pids.values()))
        with WorkerInstance(root / "data"):
            pass
    finally:
        if host.poll() is None:
            os.killpg(host.pid, signal.SIGKILL)
            host.wait(timeout=5)
        if pids is None and (root / "pids.json").exists():
            pids = json.loads((root / "pids.json").read_text())
        if pids is not None:
            for pid in pids.values():
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


@pytest.mark.skipif(os.name == "nt", reason="Unix process-family ownership")
@pytest.mark.parametrize("target", ["owner", "guardian"])
def test_supervisor_crash_terminates_the_worker_family(proxy, target):
    worker_pid = proxy.read_settings_resource("info")["pid"]
    guardian_pid = os.getpgid(worker_pid)
    assert guardian_pid != worker_pid
    os.kill(proxy._process.pid if target == "owner" else guardian_pid, signal.SIGKILL)
    deadline = time.monotonic() + 5
    while True:
        state = subprocess.run(["ps", "-p", str(worker_pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
        if (not state or state.startswith("Z")) and not proxy.diagnostics["healthy"]:
            break
        assert time.monotonic() < deadline, "A crashed supervisor left its plugin worker running"
        time.sleep(0.02)
    with pytest.raises(PluginProcessError):
        proxy.read_settings_resource("info")


def test_typed_codec_roundtrip_and_no_arbitrary_classes():
    value = SourceChangeBatch(next_cursor="cursor")
    assert read_frame(io.BytesIO(pack({"value": value}))) == {"value": value}
    with pytest.raises(ProtocolError):
        decode({"type": "os.system", "value": "unsafe"})

    @dataclass
    class LocalType:
        secret: str

    with pytest.raises(ProtocolError):
        encode(LocalType("private"))
    with pytest.raises(ProtocolError):
        read_frame(io.BytesIO(struct.pack("!I", 50_000_000)))
    with pytest.raises(ProtocolError):
        encode(float("nan"))


def test_real_child_imports_dependencies_and_scoped_boot_credentials(proxy):
    result = proxy.read_settings_resource("info")
    assert result["pid"] != os.getpid()
    assert result["boot"] == "worker-value"
    assert result["env"] is None
    assert os.environ.get("MAGI_TEST_CHILD_IMPORT") is None
    assert "worker_private_dep" not in sys.modules
    assert proxy.read_settings_resource("dependency") == "child-only dependency"
    assert proxy.read_settings_resource("host-import") is False
    assert proxy.context.credentials.get("boot") == "worker-value"
    assert proxy.diagnostics["healthy"] is True
    assert proxy.diagnostics["filesystem_confined"] is False


@pytest.mark.asyncio
async def test_source_and_settings_real_async_calls(proxy):
    _, source, _ = proxy.get_sources()[0]
    assert source.connection == proxy.connection
    context = SourceSyncContext(
        connection_id=proxy.connection.connection_id,
        source_type="process_test",
        manual=True,
        last_cursor=None,
        last_success_at=None,
        limit=10,
        runtime_paths=object(),
    )
    result = await source.collect_items(context)
    assert isinstance(result, SourceChangeBatch)
    assert result.changes[0].payload["connection_id"] == proxy.connection.connection_id
    assert result.changes[0].payload["path"] == str(proxy.context.state_dir)
    assert await proxy.start_settings_action("credential", session_id="session") == {"value": None}
    await proxy.shutdown()
    assert proxy.diagnostics["exit_code"] is not None


@pytest.mark.asyncio
async def test_recall_page_receives_asset_refs_from_its_source_worker(plugin_setup):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from magi.awareness.retrieval.service import PersonalRetrievalService
    from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
    from magi.plugins.projections import PluginProjectionService
    from magi.plugins.sources import SourceRegistry

    manifest, connection, context = plugin_setup
    manifest.projection_sources = ["process_test"]
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + '''
    def build_recall_artifacts(self, *, source_type, events, query, query_mode):
        assert source_type == "process_test"
        if query == "Unavailable photos":
            raise TypeError("Projection unavailable")
        return {"asset_refs": [
            {"asset_ref_id": "photo-" + row["event_id"], "resolver_tool": "process_echo"}
            for row in events
        ]}
''')
    events = [
        {
            "source": "process_test", "event_id": event_id, "content": "Travel album",
            "evidence_class": "external_observation",
            "content_type": "text", "score": score, "timestamp": 100,
            "metadata_json": {
                "source_plugin_id": manifest.plugin_id, "source_connection_id": connection.connection_id,
                "source_id": "process_test", "source_object_id": event_id, "source_object_version": "v1",
                "source_evidence_ref": {"resource_id": event_id, "connection_id": connection.connection_id, "version": "v1"},
            },
        }
        for event_id, score in (("one", 1.0), ("two", 0.8))
    ]
    instance = ProcessPluginProxy(manifest, connection, context)
    try:
        governance = SimpleNamespace(
            capture=AsyncMock(), unchanged=AsyncMock(return_value=True),
            visible=AsyncMock(return_value=True), all_visible=AsyncMock(return_value=True),
        )
        service = PersonalRetrievalService(
            registry=SourceRegistry(), store=None, get_connection=lambda _: connection, governance=governance,
            memory=SimpleNamespace(query=AsyncMock(return_value=RetrievalPayload(l1_events=events))),
            projection=PluginProjectionService(iter_loaded_plugins=lambda: [instance]),
        )
        seen = set()
        for offset in range(2):
            request = RetrievalQuery(query="Travel photos", limit=1, page_offset=offset)
            recall = (await service.retrieve(request, retrieval_policy="memory_only"))["recall"]
            ref, = recall["asset_refs"]
            event_id = recall["findings"][0]["memory_ref"]
            assert ref["asset_ref_id"] == "photo-" + event_id
            assert ref["resolver_tool"] == f"{connection.connection_id}:process_echo"
            assert ref["projection"]["connection_id"] == connection.connection_id
            assert [e["event_id"] for e in ref["projection"]["evidence"]] == [event_id]
            seen.add(event_id)
        assert seen == {"one", "two"}

        # An ambiguous join must not disclose an alternate row to the worker.
        events.append({**events[0], "content": "Runtime record", "evidence_class": "system_runtime"})
        request = RetrievalQuery(query="Travel photos", limit=2)
        recall = (await service.retrieve(request, retrieval_policy="memory_only"))["recall"]
        assert [ref["asset_ref_id"] for ref in recall["asset_refs"]] == ["photo-two"]
        events.pop()

        request = RetrievalQuery(query="Unavailable photos", limit=1)
        recall = (await service.retrieve(request, retrieval_policy="memory_only"))["recall"]
        assert recall["findings"][0]["memory_ref"] in seen
        assert recall["asset_refs"] == []
    finally:
        await instance.shutdown()


@pytest.mark.asyncio
async def test_source_permission_failure_survives_worker_boundary(proxy):
    _, source, _ = proxy.get_sources()[0]
    context = SourceSyncContext(
        connection_id=proxy.connection.connection_id, source_type="process_test",
        manual=True, last_cursor=None, last_success_at=None, limit=97, runtime_paths=object(),
    )
    with pytest.raises(PluginPermissionError) as caught:
        await source.collect_items(context)
    assert isinstance(caught.value, PermissionError)
    assert caught.value.code == "file_access_denied"
    assert "/protected/History" in str(caught.value)


@pytest.mark.asyncio
async def test_broker_preserves_host_identity_and_enforces_scope(plugin_setup):
    manifest, connection, context = plugin_setup
    grant = CapabilityGrant(
        grant_id="grant",
        connection_id=connection.connection_id,
        capability="test.echo",
        scopes=["allowed"],
    )
    broker = CapabilityBroker(connection, (grant,))
    seen = []

    async def echo(identity, resource, payload):
        seen.append(identity)
        return {"scope": resource, "principal": identity.principal_id, "payload": payload}

    broker.register("test.echo", echo)
    proxy = ProcessPluginProxy(manifest, connection, context, broker=broker)
    try:
        tool = proxy.get_tools()[0]()
        result = await tool.execute({}, process_tool_context(connection, principal="owner", task_id="task"))
        assert result.data["principal"] == "owner"
        assert result.data["payload"]["agent"] == "worker-agent"
        assert result.model_text == "Echo received."
        assert seen[0].connection_id == connection.connection_id
        with pytest.raises(PluginProcessError, match="RemoteHostError"):
            await tool.execute(
                {"resource": "forbidden"}, process_tool_context(connection, principal="owner")
            )
        broker.revoke("grant")
        with pytest.raises(PluginProcessError):
            await tool.execute({}, process_tool_context(connection, principal="owner"))
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_crash_contained_and_rejects_new_work(proxy):
    with pytest.raises(PluginProcessError):
        await proxy.read_settings_resource_async("crash")
    assert not proxy.diagnostics["healthy"]
    with pytest.raises(PluginProcessError):
        proxy.read_settings_resource("info")


@pytest.mark.asyncio
async def test_timeout_kills_noncooperative_sync_work(plugin_setup):
    proxy = ProcessPluginProxy(
        *plugin_setup, limits=ProcessLimits(request_timeout=0.2, cancellation_grace=0.1)
    )
    try:
        with pytest.raises(PluginProcessTimeout):
            await proxy.read_settings_resource_async("block")
        await asyncio.sleep(0.3)
        assert not proxy.diagnostics["healthy"]
        assert proxy.diagnostics["exit_code"] is not None
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_oversized_response_is_contained(proxy):
    with pytest.raises(PluginProcessError, match="ProtocolError"):
        await proxy.read_settings_resource_async("huge")
    assert proxy.read_settings_resource("info")["pid"] != os.getpid()


def test_restricted_unsupported_platform_fails_closed(tmp_path):
    with pytest.raises(ConfinementUnavailable):
        plan_confinement(
            [sys.executable],
            mode="restricted_process",
            read_roots=(),
            state_dir=tmp_path / "state",
            resources_dir=tmp_path / "resources",
            platform="win32",
        )


@pytest.mark.asyncio
async def test_cooperative_cancellation_reaches_entered_worker_action_and_keeps_it_usable(
    plugin_setup,
):
    manifest, connection, context = plugin_setup
    context.state_dir.mkdir()
    entered = context.state_dir / "entered"
    cancelled = context.state_dir / "cancelled"
    source = PLUGIN.replace(
        '        if action_id == "slow": await asyncio.sleep(60)',
        "\n".join(
            [
                '        if action_id == "slow":',
                '            (self.context.state_dir / "entered").write_text("ready")',
                "            try: await asyncio.sleep(60)",
                "            except asyncio.CancelledError:",
                '                (self.context.state_dir / "cancelled").write_text("cancelled")',
                "                raise",
            ]
        ),
    )
    (Path(manifest.plugin_dir) / "plugin.py").write_text(source)
    proxy = ProcessPluginProxy(manifest, connection, context)
    task = asyncio.create_task(proxy.start_settings_action("slow", session_id="session"))

    async def wait_for_marker(path):
        while not path.exists():
            await asyncio.sleep(0.005)

    try:
        await asyncio.wait_for(wait_for_marker(entered), timeout=3)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(wait_for_marker(cancelled), timeout=3)
        assert await proxy.start_settings_action("after-cancel", session_id="session") == {
            "status": "succeeded"
        }
        assert proxy.diagnostics["healthy"]
        assert proxy.diagnostics["pending"] == 0
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_cancellation_ignoring_plugin_is_terminated(plugin_setup):
    proxy = ProcessPluginProxy(*plugin_setup, limits=ProcessLimits(cancellation_grace=0.1))
    task = asyncio.create_task(proxy.start_settings_action("ignore", session_id="session"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)
    assert not proxy.diagnostics["healthy"]
    await proxy.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("finish_inflight", [False, True])
async def test_shutdown_drains_entered_work_or_terminates_at_deadline(
    plugin_setup, tmp_path, finish_inflight
):
    manifest, connection, context = plugin_setup
    context.state_dir.mkdir()
    entered = context.state_dir / "action-entered"
    release = context.state_dir / "action-release"
    source = PLUGIN.replace(
        '        if action_id == "slow":',
        """        if action_id == "gated":
            (self.context.state_dir / "action-entered").write_text("entered")
            while not (self.context.state_dir / "action-release").exists():
                await asyncio.sleep(0.01)
            return {"status": "succeeded", "drained": True}
        if action_id == "slow":""",
    )
    (Path(manifest.plugin_dir) / "plugin.py").write_text(source)
    proxy = ProcessPluginProxy(
        manifest, connection, context, limits=ProcessLimits(drain_timeout=1.0)
    )
    task = asyncio.create_task(proxy.start_settings_action("gated", session_id="session"))
    shutdown = None

    async def wait_until(predicate):
        while not predicate():
            await asyncio.sleep(0.005)

    try:
        await asyncio.wait_for(wait_until(entered.exists), timeout=3)
        assert not task.done()
        shutdown = asyncio.create_task(proxy.shutdown())
        await asyncio.wait_for(wait_until(lambda: proxy.diagnostics["draining"]), timeout=1)
        assert not shutdown.done()
        with pytest.raises(PluginProcessError, match="not accepting"):
            await proxy.read_settings_resource_async("info")
        if finish_inflight:
            release.write_text("continue")
            assert await asyncio.wait_for(task, timeout=2) == {
                "status": "succeeded",
                "drained": True,
            }
        await asyncio.wait_for(shutdown, timeout=3)
        if not finish_inflight:
            with pytest.raises(PluginProcessError):
                await task
        assert proxy.diagnostics["exit_code"] is not None
    finally:
        release.write_text("continue")
        await proxy.shutdown()
        await asyncio.gather(task, return_exceptions=True)
        if shutdown is not None:
            await asyncio.gather(shutdown, return_exceptions=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt requires macOS")
def test_restricted_denies_file_symlink_network_and_subprocess(plugin_setup, tmp_path):
    manifest, connection, context = plugin_setup
    secret = tmp_path / "ungranted-secret"
    secret.write_text("secret")
    context.state_dir.mkdir()
    (context.state_dir / "escape").symlink_to(secret)
    source = PLUGIN + """
    def read_settings_resource(self, resource_name):
        import socket, subprocess
        result = {}
        for key,path in [("outside", %r), ("symlink", str(self.context.state_dir / "escape"))]:
            try: open(path).read(); result[key]=True
            except PermissionError: result[key]=False
        try:
            with socket.socket() as sock: sock.connect(("127.0.0.1", 80))
            result["network"]=True
        except PermissionError: result["network"]=False
        try:
            subprocess.run(["/bin/sh", "-c", "exit 0"], check=True)
            result["subprocess"]=True
        except (PermissionError, subprocess.CalledProcessError): result["subprocess"]=False
        return result
""" % str(secret)
    (tmp_path / "package" / "plugin.py").write_text(source)
    manifest = manifest.model_copy(update={"execution_mode": "restricted_process"})
    proxy = ProcessPluginProxy(manifest, connection, context)
    try:
        assert proxy.diagnostics["filesystem_confined"] is True
        assert proxy.diagnostics["network_confined"] is True
        assert context.credentials.get("boot") == "worker-value"
        assert proxy.read_settings_resource("probe") == {
            "outside": False,
            "symlink": False,
            "network": False,
            "subprocess": False,
        }
    finally:
        proxy._terminate()


@pytest.mark.asyncio
async def test_operations_hooks_and_provider_streams_use_public_types(plugin_setup, tmp_path):
    from magi_plugin_sdk.hooks import HookContext, HookEventType, HookOutcome
    from magi_plugin_sdk.providers import (
        ModelRequest,
        ModelResult,
        ExternalAgentRequest,
        ExternalAgentResult,
        WebSearchRequest,
        WebSearchResult,
    )
    from magi_plugin_sdk.runtime import InvocationIdentity

    manifest, connection, context = plugin_setup
    source = PLUGIN.replace(
        "class TestPlugin(Plugin):",
        """
from magi_plugin_sdk.hooks import HookDecision
from magi_plugin_sdk.providers import ModelEvent, ModelResult, ExternalAgentEvent, ExternalAgentResult
from magi_plugin_sdk.runtime import OperationSpec, OperationResult
class ModelProvider:
    async def invoke(self, request):
        return ModelResult(content=request.model)
    async def stream(self, request):
        try:
            yield ModelEvent(kind="text",delta="first")
            yield ModelEvent(kind="completed", result=ModelResult(content="complete"))
        finally:
            os.environ["STREAM_CLOSED"]="yes"
class ExternalProvider:
    async def invoke(self, request):
        return ExternalAgentResult(status="succeeded",summary=request.prompt)
    async def stream(self, request):
        yield ExternalAgentEvent(kind="stdout",payload={"text":"progress"})
        yield ExternalAgentEvent(kind="completed",result=ExternalAgentResult(status="succeeded"))
from magi_plugin_sdk.providers import WebSearchRequest, WebSearchResult, WebSearchHit
class WebProvider:
    def is_ready(self): return True
    async def execute(self, request):
        assert type(request) is WebSearchRequest and set(request.model_dump()) == {"query", "num_results"}
        return WebSearchResult(results=[WebSearchHit(title=request.query,url="https://example.org/")])
class TestPlugin(Plugin):
    def get_providers(self):
        return [("model","test-model",ModelProvider()),("external_agent","test-agent",ExternalProvider()),("web_search","test-web",WebProvider())]
    def get_operations(self):
        return [OperationSpec(operation_id="echo",description="Echo",input_schema={"type":"object"},output_schema={},triggers=["user"],effect="read_only",replay="read_only")]
    async def invoke_operation(self, operation_id, arguments, identity):
        return OperationResult(status="succeeded",value={"principal":identity.principal_id})
    def get_hooks(self):
        async def handler(context):
            return HookDecision.deny("Fixture denied " + context.tool_name)
        return [("PreToolUse",handler,None)]
""",
    )
    (tmp_path / "package" / "plugin.py").write_text(source)
    proxy = ProcessPluginProxy(manifest, connection, context)
    identity = InvocationIdentity(
        invocation_id="invocation",
        plugin_id=manifest.plugin_id,
        connection_id=connection.connection_id,
        principal_id="principal",
        trigger="user",
    )
    try:
        assert proxy.get_operations()[0].operation_id == "echo"
        result = await proxy.invoke_operation("echo", {}, identity)
        assert result.value == {"principal": "principal"}
        decision = await proxy.get_hooks()[0][1](
            HookContext(event_type=HookEventType.PRE_TOOL_USE, tool_name="test")
        )
        assert decision.outcome == HookOutcome.DENY
        providers = {kind: obj for kind, _, obj in proxy.get_providers()}
        model_request = ModelRequest(identity=identity, model="fixture", messages=[])
        assert isinstance(await providers["model"].invoke(model_request), ModelResult)
        stream = providers["model"].stream(model_request)
        assert (await anext(stream)).delta == "first"
        await stream.aclose()
        events = [event async for event in providers["model"].stream(model_request)]
        assert [event.kind for event in events] == ["text", "completed"]
        agent_request = ExternalAgentRequest(
            identity=identity, prompt="fixture", workspace=str(context.state_dir)
        )
        assert isinstance(
            await providers["external_agent"].invoke(agent_request), ExternalAgentResult
        )
        assert [
            event.kind async for event in providers["external_agent"].stream(agent_request)
        ] == ["stdout", "completed"]
        assert providers["web_search"].is_ready()
        page = await providers["web_search"].execute(WebSearchRequest(query="fixture", num_results=1))
        assert isinstance(page, WebSearchResult) and page.results[0].title == "fixture"
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_channel_callbacks_and_clear_boundary_in_real_worker(plugin_setup, tmp_path):
    from magi_plugin_sdk.channels import ChannelTarget, ChannelInboundClearRequest
    from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt

    manifest, connection, context = plugin_setup
    source = PLUGIN.replace(
        "class TestPlugin(Plugin):",
        """
from contextlib import asynccontextmanager
from magi_plugin_sdk.channels import Channel, ChannelInboundClearStrategy, ChannelProviderTimeEvidence
from magi_plugin_sdk.delivery import DeliveryReceipt
class TestChannel(Channel):
    channel_type="fixture-channel"
    inbound_clear_strategy=ChannelInboundClearStrategy.PROVIDER_TIME
    def bind_message_dispatcher(self, dispatcher): self.dispatcher=dispatcher
    async def start(self):
        self.generation=await self.dispatcher.read_current_clear_generation()
    async def stop(self): pass
    async def send_typing_indicator(self,target): pass
    async def deliver(self,target,content):
        from magi_plugin_sdk.channels import OutboundContent
        assert type(content) is OutboundContent
        if content.delivery_id == "stable-delivery":
            assert content.attachments == ({"id": "file"},)
            assert content.formatting == "plaintext"
            assert content.text == "durable"
            assert not hasattr(content, "trace_available")
            assert not hasattr(content, "message_payload")
        return DeliveryReceipt(channel_id=self.channel_type,external_message_id=str(self.generation),delivered_at_ms=1,magi_session_id=target.magi_session_id,delivery_id=content.delivery_id)
    @asynccontextmanager
    async def inbound_clear_boundary(self,request):
        self.generation=request.clear_generation
        yield
class TestPlugin(Plugin):
    def get_channel(self): return TestChannel()
""",
    )
    (tmp_path / "package" / "plugin.py").write_text(source)
    proxy = ProcessPluginProxy(manifest, connection, context)

    class Dispatcher:
        async def read_current_clear_generation(self):
            return 7

    class Mapper:
        async def lookup(self, channel_type, external_chat_id):
            from magi_plugin_sdk.channels import ChannelSessionMapping

            return ChannelSessionMapping(
                channel_type=channel_type,
                external_chat_id=external_chat_id,
                magi_session_id="own-session",
                magi_user_id="own-user",
            )

        async def lookup_by_session(self, session_id):
            from magi_plugin_sdk.channels import ChannelSessionMapping

            return ChannelSessionMapping(
                channel_type="foreign:fixture-channel",
                external_chat_id="other",
                magi_session_id=session_id,
                magi_user_id="foreign-user",
            )

    channel = proxy.get_channel()
    channel.bind_message_dispatcher(Dispatcher())
    channel.bind_session_mapper(Mapper())
    try:
        await channel.start()
        assert channel.channel_type == connection.connection_id + ":fixture-channel"
        mapped = await asyncio.to_thread(
            proxy._channel_callback,
            {
                "port": "session_mapper",
                "method": "lookup",
                "args": ("fixture-channel", "chat"),
                "kwargs": {},
            },
        )
        assert mapped.channel_type == "fixture-channel"
        assert proxy._channel_sessions["own-session"].channel_type == channel.channel_type
        from magi.plugins.process_broker import CapabilityDenied

        with pytest.raises(CapabilityDenied, match="another connection"):
            await asyncio.to_thread(
                proxy._channel_callback,
                {
                    "port": "session_mapper",
                    "method": "lookup_by_session",
                    "args": ("foreign-session",),
                    "kwargs": {},
                },
            )
        with pytest.raises(PermissionError, match="another connection"):
            await channel.deliver(
                ChannelTarget(channel_type="foreign:fixture-channel", external_chat_id="other"),
                DeliveryContent(text="blocked"),
            )
        receipt = await channel.deliver(
            ChannelTarget(channel_type=channel.channel_type, external_chat_id="chat"),
            DeliveryContent(text="hello"),
        )
        assert isinstance(receipt, DeliveryReceipt)
        assert receipt.external_message_id == "7"
        assert receipt.channel_id == channel.channel_type
        receipt = await channel.deliver(
            ChannelTarget(channel_type=channel.channel_type, external_chat_id="chat", magi_session_id="own-session"),
            DeliveryContent(
                text="durable", delivery_id="stable-delivery", formatting="plaintext", attachments=({"id": "file"},),
                message_payload={"private": "note"}, trace_available=True,
            ),
        )
        assert receipt.delivery_id == "stable-delivery"
        assert receipt.magi_session_id == "own-session"
        async with channel.inbound_clear_boundary(
            ChannelInboundClearRequest(channel_type=channel.channel_type, clear_generation=8)
        ):
            receipt = await channel.deliver(
                ChannelTarget(channel_type=channel.channel_type, external_chat_id="chat"),
                DeliveryContent(text="hello"),
            )
            assert receipt.external_message_id == "8"
        await channel.stop()
    finally:
        await proxy.shutdown()


def test_declared_library_resolution_excludes_sibling_packages(plugin_setup, tmp_path):
    manifest, connection, context = plugin_setup
    library = tmp_path / "libraries" / "selected_library"
    library.mkdir(parents=True)
    (library / "__init__.py").write_text('VALUE="selected"')
    sibling = library.parent / "unselected_library"
    sibling.mkdir()
    (sibling / "__init__.py").write_text('VALUE="forbidden"')
    source = (
        PLUGIN
        + """
    def read_settings_resource(self, name):
        import selected_library
        try: import unselected_library
        except ImportError: return selected_library.VALUE
        raise RuntimeError("Unselected library was imported")
"""
    )
    (tmp_path / "package" / "plugin.py").write_text(source)
    proxy = ProcessPluginProxy(manifest, connection, context, dependency_paths=[library])
    try:
        assert proxy.read_settings_resource("libraries") == "selected"
        assert "selected_library" not in sys.modules
    finally:
        proxy._terminate()


@pytest.mark.asyncio
async def test_tool_progress_callback_stays_bound_to_host_invocation(plugin_setup, tmp_path):
    manifest, connection, context = plugin_setup
    source = PLUGIN.replace(
        'value = await get_host().call("test.echo", parameters.get("resource", "allowed"), {"agent":context.agent_id})',
        'await context.progress({"step":"working"}); value = {"done":True}',
    )
    (tmp_path / "package" / "plugin.py").write_text(source)
    proxy = ProcessPluginProxy(manifest, connection, context)
    progress = []

    async def publish(value):
        progress.append(value)

    try:
        tool = proxy.get_tools()[0]()
        result = await tool.execute(
            {}, process_tool_context(connection, principal="principal", progress=publish)
        )
        assert result.success and progress == [{"step": "working"}]
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_resource_and_source_broker_enforce_connection_and_emit_host_identity(
    plugin_setup, tmp_path
):
    from magi.plugins.process_broker import bind_source_services, CapabilityDenied
    from magi.awareness.source_store import SourceStore
    from magi_plugin_sdk.runtime import InvocationIdentity, SourceChange

    manifest, connection, context = plugin_setup
    capabilities = {
        "resources.create": [connection.connection_id],
        "resources.read": [connection.connection_id],
        "source.emit": ["process_test"],
    }
    grants = tuple(
        CapabilityGrant(
            grant_id="grant-" + str(index),
            connection_id=connection.connection_id,
            capability=key,
            scopes=value,
        )
        for index, (key, value) in enumerate(capabilities.items())
    )
    broker = CapabilityBroker(connection, grants)
    store = SourceStore(tmp_path / "source-store.db")
    emitted = []

    async def emit(envelope):
        emitted.append(envelope)
        return object()

    bind_source_services(
        broker,
        get_connection=lambda _: connection,
        source_store=store,
        emit_change=emit,
        source_types=frozenset({"process_test"}),
    )
    identity = InvocationIdentity(
        invocation_id="invocation",
        plugin_id=manifest.plugin_id,
        connection_id=connection.connection_id,
        principal_id="principal",
        trigger="ingress",
    )
    ref = await broker.invoke(
        identity,
        "resources.create",
        connection.connection_id,
        {"content": b"source content", "media_type": "text/plain"},
    )
    assert (
        await broker.invoke(identity, "resources.read", connection.connection_id, ref)
        == b"source content"
    )
    change = SourceChange(object_id="object", version="version", resources=[ref])
    assert await broker.invoke(identity, "source.emit", "process_test", {"change": change}) == {
        "accepted": True
    }
    assert emitted[0]["connection_id"] == connection.connection_id
    with pytest.raises(CapabilityDenied):
        await broker.invoke(
            identity, "source.emit", "process_test", {"change": change, "connection_id": "another"}
        )
    with pytest.raises(CapabilityDenied):
        await broker.invoke(
            identity,
            "resources.read",
            connection.connection_id,
            ref.model_copy(update={"connection_id": "another"}),
        )


def test_venv_runtime_paths_work_without_site_startup(tmp_path):
    from magi.plugins.process_runtime import _interpreter_paths
    import subprocess

    executable = tmp_path / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "venv")], check=True
    )
    paths = _interpreter_paths(str(executable))
    assert all(str(tmp_path / "venv") in path for path in paths["paths"])
    from pathlib import Path

    library = Path(paths["paths"][0])
    library.mkdir(parents=True, exist_ok=True)
    (library / "runtime_probe.py").write_text("VALUE = 'environment-only'")
    (library / "sitecustomize.py").write_text("raise RuntimeError('Unexpected site startup')")
    probe = (
        f"import sys;sys.path[:0]={paths['paths']!r};"
        "import runtime_probe;assert runtime_probe.VALUE == 'environment-only';"
        "assert 'sitecustomize' not in sys.modules"
    )
    subprocess.run([paths["executable"], "-I", "-S", "-c", probe], check=True)


@pytest.mark.asyncio
async def test_host_can_grant_after_catalog_but_not_duplicate_foreign_or_closed(plugin_setup):
    from magi.plugins.process_broker import CapabilityDenied
    from magi_plugin_sdk.runtime import InvocationIdentity

    _, connection, _ = plugin_setup
    broker = CapabilityBroker(connection)
    broker.register("source.emit", lambda identity, resource, payload: payload)
    identity = InvocationIdentity(
        invocation_id="invoke",
        plugin_id=connection.plugin_id,
        connection_id=connection.connection_id,
        principal_id="principal",
        trigger="system",
    )
    grant = CapabilityGrant(
        grant_id="later",
        connection_id=connection.connection_id,
        capability="source.emit",
        scopes=["owned-source"],
    )
    with pytest.raises(CapabilityDenied):
        await broker.invoke(identity, "source.emit", "owned-source", {})
    with pytest.raises(CapabilityDenied):
        broker.grant(grant.model_copy(update={"connection_id": "another"}))
    broker.grant(grant)
    assert await broker.invoke(identity, "source.emit", "owned-source", {"ok": True}) == {
        "ok": True
    }
    grant.scopes.append("injected-after-grant")
    with pytest.raises(CapabilityDenied):
        await broker.invoke(identity, "source.emit", "injected-after-grant", {})
    with pytest.raises(ValueError, match="already registered"):
        broker.grant(grant)
    broker.close()
    with pytest.raises(CapabilityDenied):
        broker.grant(grant.model_copy(update={"grant_id": "new"}))


@pytest.mark.asyncio
async def test_source_query_crosses_real_worker(plugin_setup):
    from magi_plugin_sdk.source_query import SourceQueryRequest, SourceQueryResult
    manifest, _, _ = plugin_setup
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + '''
from magi_plugin_sdk import SourceQueryCapabilities, SourceQueryResult, SourceEvidence, SourceCoverage
class Source(Source):
    async def query_source(self, request):
        return SourceQueryResult(items=[SourceEvidence(object_id="m1", version="v1", text=request.scope.query)],
            coverage=SourceCoverage(scope=request.scope, checked_at=time.time(), completeness="complete"))
class TestPlugin(TestPlugin):
    def get_sources(self):
        return [("mail", Source(), SourceSpec(source_id="mail", display_name="Mail", domain="mail",
            query_capabilities=SourceQueryCapabilities(provider="test")))]
''')
    instance = ProcessPluginProxy(*plugin_setup)
    try:
        _, source, spec = instance.get_sources()[0]
        assert spec.query_capabilities.provider == "test"
        result = await source.query_source(SourceQueryRequest(scope={"query": "travel"}))
        assert isinstance(result, SourceQueryResult)
        assert result.items[0].text == "travel"
    finally:
        await instance.shutdown()


@pytest.mark.asyncio
async def test_worker_callback_retains_only_its_host_invocation_context(plugin_setup, monkeypatch):
    from contextvars import ContextVar
    from functools import partial

    marker = ContextVar("audience", default="unbound")
    monkeypatch.setattr(ProcessPluginProxy, "_launch", lambda *args: None)
    proxy = ProcessPluginProxy(*plugin_setup)
    loop = asyncio.get_running_loop()

    async def read():
        result = marker.get()
        marker.set("changed")
        return result

    try:
        parents = []
        for audience in ("a", "b"):
            token = marker.set(audience)
            parent, _ = proxy._begin("tool", {}, timeout=10, identity=None, loop=loop, tool_context=object())
            parents.append(parent)
            marker.reset(token)
        values = await asyncio.gather(*(
            loop.run_in_executor(None, partial(proxy._run_host_callback, read(), parent=key, loop=loop, timeout=5))
            for key in parents + parents
        ))
        assert values == ["a", "b", "a", "b"]
        assert marker.get() == "unbound"

        token = marker.set("unrelated-private-chat")
        try:
            source, _ = proxy._begin("source", {}, timeout=10, identity=None, loop=loop)
            assert await asyncio.to_thread(
                proxy._run_host_callback, read(), parent=source, loop=loop, timeout=5,
            ) == "unbound"
        finally:
            marker.reset(token)
    finally:
        proxy._callbacks.shutdown()


@pytest.mark.asyncio
async def test_worker_validation_and_result_use_original_caller(plugin_setup):
    from magi.agent.execution.plugin_operation_invoker import build_plugin_operation_invoker
    from magi.plugins.operation_authorization import build_host_invocation
    from magi.plugins.operations import PluginOperationRegistry
    from magi.tools.registry import ToolRegistry

    manifest, connection, _ = plugin_setup
    await asyncio.to_thread(Path(manifest.plugin_dir, "plugin.py").write_text, PLUGIN + '''
class EchoTool(EchoTool):
    def _init_schema(self):
        self.schema = ToolSchema(name="probe", description="Probe", category="test",
                                 effect_class="read_only", effect_replay_policy="read_only")

    async def validate_parameters(self, parameters):
        await get_host().call("test.echo", "allowed", {"phase": "validate"})
        return True, None

    async def after_execution(self, result, context):
        await get_host().call("test.echo", "allowed", {"phase": "result"})
        return result
''')
    broker = CapabilityBroker(connection, (CapabilityGrant(
        grant_id="echo", connection_id=connection.connection_id, capability="test.echo", scopes=["allowed"],
    ),))
    observations = []

    async def echo(identity, resource, payload):
        observations.append((identity, payload.get("phase", "execute")))
        return {"ok": True}

    broker.register("test.echo", echo)
    proxy = ProcessPluginProxy(*plugin_setup, broker=broker)
    try:
        tools = ToolRegistry()
        registry = PluginOperationRegistry(
            tools, invoke_tool=build_plugin_operation_invoker(tools), get_connection=lambda _: connection,
            authorize=lambda *_: True,
        )
        registry.register_tool(
            plugin_id=manifest.plugin_id, connection_id=connection.connection_id, tool_class=proxy.get_tools()[0],
        )
        caller = build_host_invocation(connection, trigger="user", session_id="session", task_id="job")
        result = await registry.invoke(connection.connection_id, "probe", {}, identity=caller)
        assert result.status == "succeeded", result
        assert observations == [(caller, phase) for phase in ("validate", "execute", "result")]
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_ingestion_metadata_crosses_real_worker_in_one_result(proxy):
    _, source, _ = (await asyncio.to_thread(proxy.get_sources))[0]
    output = SourceOutput(
        source_type="process_test",
        source_item_id="entry-1",
        occurred_at=1000,
        captured_at=1001,
        activity=SourceActivity(
            source=ActivityFacet(code="book", i18n_key="source.book", fallback="Book"),
            action=ActivityFacet(code="read", i18n_key="action.read", fallback="Read"),
        ),
        narration=SourceNarration(body="A chapter"),
    )
    metadata = await source.prepare_ingestion_metadata(output, language="en")
    assert isinstance(metadata, SourceIngestionMetadata)
    assert (metadata.source_label, metadata.action_label) == ("Book", "Read")
    assert metadata.idempotency_key == "entry-1"
    assert metadata.source_fingerprint

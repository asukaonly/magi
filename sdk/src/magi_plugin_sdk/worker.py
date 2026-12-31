"""Supervised Python plugin worker. Run only through the host launcher.

The protocol input is not an API for arbitrary Python evaluation. Plugin code is
imported only after version agreement and the native confinement probe succeeds.
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import os
import socket
import sys
import threading
import uuid
from concurrent.futures import Future, InvalidStateError
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .base import Plugin
from .context import PluginContext
from .history_transport import stream_history_import
from .host_services import RemoteHostServices
from .i18n import language_context
from .runtime import (
    PLUGIN_PROTOCOL_VERSION,
    SDK_VERSION,
    PluginHandshake,
    ResourceRef,
    SourceChange,
)
from .transport import (
    MAX_FRAME_BYTES,
    ProtocolError,
    WorkerRuntimePaths,
    pack,
    read_frame,
    write_frame,
)
from .versioning import validate_sdk_requirement
from .worker_catalog import CHANNEL_PORTS, WorkerCatalog
from .worker_imports import install_library_imports

_request_id: ContextVar[str] = ContextVar("worker_request_id", default="bootstrap")
_host: WorkerHost | None = None


class RemoteHostError(RuntimeError):
    """The scoped host broker denied or failed a request."""


async def _await_callback(future: Future[Any], timeout: float) -> Any:
    """Bound a callback without losing cancellation to concurrent completion."""
    wrapped = asyncio.wrap_future(future)
    try:
        done, _ = await asyncio.wait((wrapped,), timeout=timeout)
        if not done:
            raise asyncio.TimeoutError("Host callback deadline expired")
        return wrapped.result()
    finally:
        if not wrapped.done():
            wrapped.cancel()
        elif not wrapped.cancelled():
            wrapped.exception()


class WorkerHost:
    """The only worker-facing entry to explicitly granted host capabilities."""

    def __init__(self, server: WorkerServer) -> None:
        self.server = server

    async def call(self, capability: str, resource: str, payload: Any = None) -> Any:
        future = self.server.callback(
            "capability",
            {"capability": capability, "resource": resource, "payload": payload},
        )
        return await _await_callback(future, self.server.callback_timeout)


class WorkerCredentials:
    """Synchronous scoped credential callbacks; no connection selector exists."""

    def __init__(self, server: WorkerServer) -> None:
        self._server = server

    def get(self, key: str) -> str | None:
        return self._call("get", key)

    def set(self, key: str, value: str) -> None:
        self._call("set", key, value)

    def delete(self, key: str) -> None:
        self._call("delete", key)

    def _call(self, method: str, key: str, value: str | None = None) -> Any:
        if not isinstance(key, str) or not key or len(key) > 256:
            raise ValueError("Credential key must be a nonempty bounded string")
        future = self._server.callback(
            "credential", {"method": method, "key": key, "value": value}
        )
        return future.result(timeout=self._server.callback_timeout)


class RemoteChannelPort:
    def __init__(self, server: WorkerServer, port: str) -> None:
        self.server, self.port = server, port

    def __getattr__(self, method: str) -> Any:
        if method not in CHANNEL_PORTS[self.port]:
            raise AttributeError(method)

        async def invoke(*args: Any, **kwargs: Any) -> Any:
            future = self.server.callback(
                "channel",
                {"port": self.port, "method": method, "args": args, "kwargs": kwargs},
                parent="channel",
            )
            return await _await_callback(future, self.server.callback_timeout)

        return invoke


class WorkerProgress:
    def __init__(self, server: WorkerServer) -> None:
        self.server = server

    async def __call__(self, value: dict[str, Any]) -> None:
        future = self.server.callback("progress", {"value": value})
        await _await_callback(future, self.server.callback_timeout)


class RemoteSourceEmitter:
    def __init__(self, server: WorkerServer, lease: str) -> None:
        self.server, self.lease = server, lease

    async def _call(self, method: str, value: Any) -> Any:
        future = self.server.callback(
            "source", {"method": method, "value": value}, parent=self.lease
        )
        return await _await_callback(future, self.server.callback_timeout)

    async def emit(self, change: SourceChange) -> None:
        await self._call("emit", change)

    async def create_resource(
        self, content: bytes, *, media_type: str, display_name: str = ""
    ) -> ResourceRef:
        return await self._call("create_resource", {
            "content": content, "media_type": media_type, "display_name": display_name,
        })

    async def read_resource(self, reference: ResourceRef) -> bytes:
        return await self._call("read_resource", reference)


def get_host() -> WorkerHost:
    """Return the worker's scoped host capability client."""
    if _host is None:
        raise RuntimeError(
            "Host capability client is only available inside a plugin worker"
        )
    return _host


class WorkerServer:
    def __init__(self, reader: Any, writer: Any) -> None:
        self.reader, self.writer = reader, writer
        self.write_lock = threading.Lock()
        self.callbacks: dict[str, Future[Any]] = {}
        self.callback_lock = threading.Lock()
        self.tasks: dict[str, asyncio.Task[Any]] = {}
        self.catalog: WorkerCatalog | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.max_frame_bytes = MAX_FRAME_BYTES
        self.max_inflight = 16
        self.callback_timeout = 30.0
        self.stopping = False
        self.channel_boundaries: dict[str, Any] = {}
        self.streams: dict[str, Any] = {}
        self.stream_busy: set[str] = set()
        self.source_watches: dict[str, asyncio.Task[None]] = {}

    def send(self, message: dict[str, Any]) -> None:
        data = pack(message, self.max_frame_bytes)
        with self.write_lock:
            write_frame(self.writer, data)

    def callback(
        self, kind: str, payload: dict[str, Any], *, parent: str | None = None
    ) -> Future[Any]:
        identifier = uuid.uuid4().hex
        future: Future[Any] = Future()
        with self.callback_lock:
            if len(self.callbacks) >= self.max_inflight:
                raise RemoteHostError("Worker callback limit reached")
            self.callbacks[identifier] = future
        future.add_done_callback(lambda _: self._forget_callback(identifier))
        try:
            self.send(
                {
                    "kind": "callback",
                    "id": identifier,
                    "parent": parent or _request_id.get(),
                    "callback": kind,
                    "payload": payload,
                }
            )
        except BaseException:
            self._forget_callback(identifier)
            raise
        return future

    def _forget_callback(self, identifier: str) -> None:
        with self.callback_lock:
            self.callbacks.pop(identifier, None)

    def _reader(self) -> None:
        try:
            while not self.stopping:
                frame = read_frame(self.reader, self.max_frame_bytes)
                if frame.get("kind") == "callback_result":
                    with self.callback_lock:
                        future = self.callbacks.get(frame.get("id"))
                    if future is None or future.done():
                        continue
                    try:
                        if frame.get("ok") is True:
                            future.set_result(frame.get("result"))
                        else:
                            future.set_exception(
                                RemoteHostError(
                                    str(frame.get("error", "Host callback failed"))
                                )
                            )
                    except InvalidStateError:
                        # The event loop can cancel after the reader's done
                        # check. A late reply must not kill the transport thread.
                        if not future.cancelled():
                            raise
                else:
                    self.loop.call_soon_threadsafe(self._receive, frame)
        except (EOFError, OSError, ProtocolError):
            if self.loop is not None:
                self.loop.call_soon_threadsafe(self._transport_closed)

    def _transport_closed(self) -> None:
        self.stopping = True
        for task in tuple(self.tasks.values()):
            task.cancel()
        for task in tuple(self.source_watches.values()):
            task.cancel()
        self.done.set()

    def _receive(self, frame: dict[str, Any]) -> None:
        kind, identifier = frame.get("kind"), frame.get("id")
        if kind == "cancel":
            task = self.tasks.get(identifier)
            if task is not None:
                task.cancel()
            return
        if (
            kind != "request"
            or not isinstance(identifier, str)
            or len(identifier) > 128
            or identifier in self.tasks
        ):
            self._transport_closed()
            return
        if self.stopping or len(self.tasks) >= self.max_inflight:
            self.send(
                {
                    "kind": "response",
                    "id": identifier,
                    "ok": False,
                    "error": "Worker request capacity exhausted",
                }
            )
            return
        self.tasks[identifier] = asyncio.create_task(self._execute(identifier, frame))

    async def _execute(self, identifier: str, frame: dict[str, Any]) -> None:
        token = _request_id.set(identifier)
        try:
            method = frame.get("method")
            if method == "initialize":
                result = self._initialize(frame["payload"])
            elif self.catalog is None:
                raise ProtocolError("Worker must initialize before invocation")
            elif method == "invoke":
                payload = frame["payload"]
                if payload["target"].startswith("get_history_importers:"):
                    raise ProtocolError("History imports require a bounded stream")
                if payload["target"] == "plugin" and payload["method"] == "shutdown":
                    for lease in tuple(self.source_watches):
                        await self._stop_source_watch(lease)
                args, kwargs = payload.get("args", ()), payload.get("kwargs", {})
                from .tools import ToolExecutionContext

                def bind_context(value: Any) -> Any:
                    if not isinstance(value, ToolExecutionContext):
                        return value
                    return value.model_copy(update={
                        "progress": WorkerProgress(self) if payload.get("progress") else None,
                        "host": RemoteHostServices(self._host_service_callback, payload.get("host_methods", ())),
                    })

                args = tuple(bind_context(value) for value in args)
                kwargs = {key: bind_context(value) for key, value in kwargs.items()}
                language = payload.get("language")
                normalized_language = str(language).strip() if isinstance(language, str) and language.strip() else None
                with language_context(normalized_language):
                    result = self.catalog.method(payload["target"], payload["method"])(
                        *args, **kwargs
                    )
                    if inspect.isawaitable(result):
                        result = await result
            elif method == "start_source_watch":
                payload = frame["payload"]
                lease = payload["lease"]
                if not isinstance(lease, str) or not lease.startswith("source:") or lease in self.source_watches:
                    raise ProtocolError("Invalid source subscription")
                if len(self.source_watches) >= self.max_inflight:
                    raise ProtocolError("Source subscription capacity exhausted")
                watch = self.catalog.method(payload["target"], "watch")
                task = asyncio.create_task(self._watch_source(
                    lease, watch, payload["context"]
                ))
                self.source_watches[lease] = task
                result = None
            elif method == "stop_source_watch":
                await self._stop_source_watch(frame["payload"]["lease"])
                result = None
            elif method == "stream_open":
                payload = frame["payload"]
                if len(self.streams) >= self.max_inflight:
                    raise ProtocolError("Worker stream capacity exhausted")
                target = payload["target"]
                if target.startswith("get_history_importers:") and payload["method"] == "parse":
                    iterator = stream_history_import(
                        self.catalog.method(target, "parse"), payload["request"]
                    )
                elif target.startswith(("provider:", "object-store:")) and payload["method"] == "stream":
                    iterator = self.catalog.method(target, "stream")(payload["request"])
                    if inspect.isawaitable(iterator):
                        iterator = await iterator
                else:
                    raise ProtocolError("Worker stream method is not allowed")
                if not hasattr(iterator, "__anext__"):
                    raise ProtocolError("Provider stream must be an async iterator")
                stream_id = uuid.uuid4().hex
                self.streams[stream_id] = iterator
                result = {"stream_id": stream_id}
            elif method == "stream_next":
                stream_id = frame["payload"]["stream_id"]
                if stream_id in self.stream_busy:
                    raise ProtocolError(
                        "Concurrent reads of one provider stream are forbidden"
                    )
                iterator = self.streams[stream_id]
                self.stream_busy.add(stream_id)
                try:
                    result = {"done": False, "item": await iterator.__anext__()}
                except StopAsyncIteration:
                    self.streams.pop(stream_id, None)
                    result = {"done": True}
                finally:
                    self.stream_busy.discard(stream_id)
            elif method == "stream_close":
                stream_id = frame["payload"]["stream_id"]
                iterator = self.streams.pop(stream_id, None)
                if iterator is not None and hasattr(iterator, "aclose"):
                    await iterator.aclose()
                result = None
            elif method == "bind_channel":
                channel = self.catalog.targets["channel"][0]
                for port in frame["payload"]["ports"]:
                    if port not in CHANNEL_PORTS:
                        raise ProtocolError("Unknown channel port")
                    getattr(channel, "bind_" + port)(RemoteChannelPort(self, port))
                result = None
            elif method == "channel_boundary":
                payload = frame["payload"]
                if payload["enter"]:
                    if self.channel_boundaries:
                        raise RuntimeError("Channel clear boundary already active")
                    boundary = self.catalog.targets["channel"][
                        0
                    ].inbound_clear_boundary(payload["request"])
                    await boundary.__aenter__()
                    self.channel_boundaries[payload["boundary_id"]] = boundary
                else:
                    boundary = self.channel_boundaries.pop(payload["boundary_id"])
                    await boundary.__aexit__(None, None, None)
                result = None
            elif method == "ingress_catalog":
                entries = self.catalog.plugin.get_plugin_ingress_registrations(
                    runtime_paths=WorkerRuntimePaths(
                        self.catalog.plugin.context.state_dir
                    )
                )
                result = []
                for index, entry in enumerate(entries):
                    target = f"ingress:{index}"
                    self.catalog.targets[target] = (
                        entry.handler,
                        frozenset({"handle_event"}),
                    )
                    result.append(
                        {
                            "target": target,
                            "plugin_target": entry.plugin_target,
                            "event_type": entry.event_type,
                            "replay_safe": entry.replay_safe,
                        }
                    )
            else:
                raise ProtocolError("Unknown worker request method")
            self.send(
                {"kind": "response", "id": identifier, "ok": True, "result": result}
            )
        except asyncio.CancelledError:
            self.send(
                {
                    "kind": "response",
                    "id": identifier,
                    "ok": False,
                    "error": "Plugin invocation cancelled",
                    "code": "cancelled",
                }
            )
        except BaseException as exc:  # noqa: BLE001 - Contain arbitrary plugin exceptions.
            from .ingress import classify_ingress_error
            # Exception text is bounded. Do not transmit tracebacks or locals.
            self.send(
                {
                    "kind": "response",
                    "id": identifier,
                    "ok": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:1024]}",
                    "permission_error": (
                        "file_access_denied" if getattr(exc, "filename", None) else "permission_required"
                    ) if isinstance(exc, PermissionError) else None,
                    "ingress_error": classify_ingress_error(exc) if method == "invoke" and str(payload.get("target", "")).startswith("ingress:") else None,
                }
            )
        finally:
            self.tasks.pop(identifier, None)
            _request_id.reset(token)

    async def _host_service_callback(self, kind: str, payload: dict[str, object]) -> object:
        future = self.callback(kind, payload)
        # Interactive services have their own bounded timeout. The host's
        # original invocation deadline remains the outer authority.
        return await _await_callback(future, max(self.callback_timeout, 301.0))

    async def _watch_source(self, lease: str, watch: Any, context: Any) -> None:
        try:
            await watch(context, RemoteSourceEmitter(self, lease))
        except asyncio.CancelledError:
            if lease in self.source_watches and not self.stopping:
                self.send({"kind": "source_failure", "lease": lease})
            raise
        except Exception:  # noqa: BLE001 - Report plugin watcher failures to the host.
            if lease in self.source_watches and not self.stopping:
                self.send({"kind": "source_failure", "lease": lease})
        else:
            if lease in self.source_watches and not self.stopping:
                self.send({"kind": "source_failure", "lease": lease})

    async def _stop_source_watch(self, lease: str) -> None:
        task = self.source_watches.pop(lease, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _initialize(self, payload: dict[str, Any]) -> dict[str, Any]:
        global _host
        if self.catalog is not None:
            raise ProtocolError("Worker already initialized")
        handshake = payload["handshake"]
        if (
            not isinstance(handshake, PluginHandshake)
            or handshake.protocol_version != PLUGIN_PROTOCOL_VERSION
            or handshake.sdk_version != SDK_VERSION
        ):
            raise ProtocolError("Plugin protocol agreement failed")
        manifest, connection = payload["manifest"], payload["connection"]
        if (
            handshake.plugin_id != manifest.plugin_id
            or handshake.connection_id != connection.connection_id
            or connection.plugin_id != manifest.plugin_id
        ):
            raise ProtocolError("Plugin handshake identity mismatch")
        try:
            validate_sdk_requirement(
                manifest.min_sdk_version,
                protocol_version=manifest.protocol_version,
                sdk_version=SDK_VERSION,
            )
        except ValueError as exc:
            raise ProtocolError(str(exc)) from exc
        self.max_inflight = payload["max_inflight"]
        self.callback_timeout = payload["callback_timeout"]
        state_dir, resources_dir = payload["state_dir"], payload["resources_dir"]
        if payload["confinement"] == "macos-seatbelt":
            _verify_confinement(payload["probe_path"])
        elif manifest.execution_mode == "trusted_process":
            _configure_background_process()
        context = PluginContext(
            connection, state_dir, resources_dir, WorkerCredentials(self)
        )
        root = Path(manifest.plugin_dir).resolve()
        entry = (root / (manifest.entry_module.replace(".", "/") + ".py")).resolve()
        if not entry.is_relative_to(root) or not entry.is_file():
            raise ProtocolError("Plugin entrypoint is outside its package")
        # Only this worker imports package-local dependencies. SDK modules were
        # loaded before these paths, and site .pth startup code is disabled.
        library_roots = [Path(path).resolve() for path in payload["dependency_paths"]]
        install_library_imports(library_roots)
        for path in reversed(
            [root / ".deps", *(path / ".deps" for path in library_roots)]
        ):
            resolved = Path(path).resolve()
            if resolved.is_dir():
                sys.path.insert(0, str(resolved))
        _host = WorkerHost(self)
        spec = importlib.util.spec_from_file_location(
            "_magi_external_plugin", entry, submodule_search_locations=[str(root)]
        )
        if spec is None or spec.loader is None:
            raise ProtocolError("Plugin module cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        cls = getattr(module, manifest.entry_class)
        if not isinstance(cls, type) or not issubclass(cls, Plugin):
            raise ProtocolError("Plugin entry class must implement the SDK Plugin")
        plugin = cls()
        plugin.configure(manifest=manifest, connection=connection, context=context)
        self.catalog = WorkerCatalog(plugin)
        return {
            "handshake": handshake,
            "catalog": self.catalog.describe(),
            "pid": os.getpid(),
            "confinement_verified": payload["confinement"] == "macos-seatbelt",
        }

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.done = asyncio.Event()
        threading.Thread(target=self._reader, name="plugin-input", daemon=True).start()
        await self.done.wait()
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks.values()), return_exceptions=True)
        if self.source_watches:
            await asyncio.gather(*tuple(self.source_watches.values()), return_exceptions=True)


def _verify_confinement(probe_path: Path) -> None:
    # The host creates this known-readable file outside all allowed roots.
    try:
        with open(probe_path, "rb") as stream:
            stream.read(1)
    except PermissionError:
        pass
    else:
        raise RuntimeError("Filesystem confinement probe failed")
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
    except PermissionError:
        pass
    else:
        raise RuntimeError("Network confinement probe failed")


def _configure_background_process() -> None:
    if sys.platform != "darwin":
        return
    import ctypes

    # Register before plugin imports so Cocoa cannot promote Python into a GUI app.
    services = ctypes.CDLL(
        "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
    )
    process_serial_number = ctypes.c_uint32 * 2
    current_process = process_serial_number(0, 2)  # kCurrentProcess
    # Standalone Python already registers as BackgroundOnly. Launch Services
    # rejects a second transformation with paramErr, even though it is healthy.
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    pointer = ctypes.c_void_p
    copy_info = ctypes.CFUNCTYPE(pointer, ctypes.POINTER(process_serial_number), ctypes.c_uint32)(
        ("ProcessInformationCopyDictionary", services)
    )
    create_key = ctypes.CFUNCTYPE(pointer, pointer, ctypes.c_char_p, ctypes.c_uint32)(
        ("CFStringCreateWithCString", cf)
    )
    lookup = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("CFDictionaryGetValue", cf))
    release = ctypes.CFUNCTYPE(None, pointer)(("CFRelease", cf))
    info = copy_info(ctypes.byref(current_process), 0xFFFFFFFF)
    key = create_key(None, b"LSBackgroundOnly", 0x08000100)  # kCFStringEncodingUTF8
    try:
        if info and key and lookup(info, key) == pointer.in_dll(cf, "kCFBooleanTrue").value:
            return
    finally:
        if key:
            release(key)
        if info:
            release(info)
    transform = services.TransformProcessType
    transform.argtypes = [ctypes.POINTER(process_serial_number), ctypes.c_uint32]
    transform.restype = ctypes.c_int32
    status = transform(ctypes.byref(current_process), 2)  # kProcessTransformToBackgroundApplication
    if status != 0:
        raise OSError(status, "Could not configure macOS plugin worker as background-only")


def main() -> None:
    # Python and native plugin stdout writes cannot corrupt the protocol stream.
    reader = os.fdopen(os.dup(sys.stdin.fileno()), "rb", buffering=0)
    writer = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    try:
        asyncio.run(WorkerServer(reader, writer).run())
    finally:
        reader.close()
        writer.close()


if __name__ == "__main__":
    main()

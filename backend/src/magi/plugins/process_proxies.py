"""Host-side SDK contribution adapters; never import external plugin modules."""

from __future__ import annotations

from contextlib import aclosing, asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
import uuid

from magi_plugin_sdk.channels import Channel, ChannelTarget
from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt
from magi_plugin_sdk.history_imports import HISTORY_IMPORT_PARSE_TIMEOUT_SECONDS, HistoryImportParseResult
from magi_plugin_sdk.history_transport import receive_history_import
from magi_plugin_sdk.audio import (
    AudioClip, AudioOutputChannel, AudioOutputTarget, AudioPlaybackReceipt, AudioTargetInfo,
)
from magi_plugin_sdk.sources import Source, SourceIngestionMetadata, SourceOutput
from magi_plugin_sdk.providers import WebSearchRequest, WebSearchResult
from magi_plugin_sdk.tools import Tool, ToolExecutionContext, ToolResult
from magi_plugin_sdk.runtime import InvocationIdentity
from magi_plugin_sdk.worker_catalog import SOURCE_METHODS

from .object_proxy import ObjectStoreProxy


class HistoryImporterProxy:
    """Keep each normalized archive under one pull deadline and close on failure."""

    def __init__(self, owner: Any, target: str) -> None:
        self.owner, self.target = owner, target

    async def parse(self, paths: list[Path], **options: str | None) -> HistoryImportParseResult:
        from .i18n import resolve_host_plugin_language

        request = {
            "paths": paths,
            "options": options,
            "language": resolve_host_plugin_language(),
            "frame_limit": self.owner.limits.max_frame_bytes,
        }
        async with aclosing(self.owner.iter_stream(
            self.target, request, method="parse", timeout=HISTORY_IMPORT_PARSE_TIMEOUT_SECONDS,
        )) as chunks:
            return await receive_history_import(chunks)


class AsyncObjectProxy:
    def __init__(self, owner: Any, target: str, methods: set[str]) -> None:
        self.owner, self.target, self.methods = owner, target, methods

    def __getattr__(self, name: str) -> Any:
        if name not in self.methods:
            raise AttributeError(name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            return await self.owner.invoke(self.target, name, *args, **kwargs)

        return call

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if "__call__" not in self.methods:
            raise TypeError("Proxy is not callable")
        return await self.owner.invoke(self.target, "__call__", *args, **kwargs)


class SourceProxy(Source):
    def __init__(self, owner: Any, descriptor: dict[str, Any]) -> None:
        super().__init__()
        self.owner, self.target = owner, descriptor["target"]
        self._methods = set(descriptor["methods"])
        self.source_id = descriptor["id"]
        if "object_store" in descriptor:
            self.object_store = ObjectStoreProxy(owner, self.target, descriptor["object_store"])
        for name, value in descriptor["attributes"].items():
            setattr(self, name, value)
        self.bind_plugin_context(
            plugin_id=owner.plugin_id,
            plugin_dir=owner.manifest.plugin_dir,
            connection=owner.connection,
            context=owner.context,
        )

    async def collect_items(self, context: Any) -> Any:
        return await self.owner.invoke(self.target, "collect_items", context)

    async def start_watch(self, context: Any) -> None:
        await self.owner.start_source_watch(self.target, context)

    async def stop_watch(self) -> None:
        await self.owner.stop_source_watch(self.target)

    async def discover_changes(self, *args: Any, **kwargs: Any) -> Any:
        return await self.owner.invoke(self.target, "discover_changes", *args, **kwargs)

    async def fetch_item(self, item: dict[str, Any]) -> Any:
        return await self.owner.invoke(self.target, "fetch_item", item)

    async def build_output(self, item: dict[str, Any]) -> Any:
        return await self.owner.invoke(self.target, "build_output", item)

    async def extract_metadata(self, item: dict[str, Any]) -> Any:
        return await self.owner.invoke(self.target, "extract_metadata", item)

    async def clear_user_content(self, context: Any) -> None:
        await self.stop_watch()
        await self.owner.invoke(self.target, "clear_user_content", context)

    def t(self, key: str, *args: Any, **kwargs: Any) -> str:
        if "language" not in kwargs and not args:
            from .i18n import resolve_host_plugin_language

            kwargs["language"] = resolve_host_plugin_language()
        result = self.owner.invoke_sync(self.target, "t", key, *args, **kwargs)
        if not isinstance(result, str):
            raise TypeError("Source translation must be a string")
        return result

    async def prepare_ingestion_metadata(
        self,
        output: SourceOutput,
        *,
        language: str | None = None,
        include_idempotency_key: bool = True,
    ) -> SourceIngestionMetadata:
        from .i18n import resolve_host_plugin_language

        result = await self.owner.invoke(
            self.target,
            "prepare_ingestion_metadata",
            output,
            language=language or resolve_host_plugin_language(),
            include_idempotency_key=include_idempotency_key,
        )
        if not isinstance(result, SourceIngestionMetadata):
            raise TypeError("Source must return SourceIngestionMetadata")
        return result

    def __getattr__(self, name: str) -> Any:
        if name not in SOURCE_METHODS or name not in self._methods:
            raise AttributeError(name)

        async def call(*args: Any, **kwargs: Any) -> Any:
            return await self.owner.invoke(self.target, name, *args, **kwargs)

        return call


class ProcessTool(Tool):
    """Dispatch worker methods under the original host invocation."""

    def __init__(self, owner: Any, descriptor: dict[str, Any]) -> None:
        self._owner = owner
        self._descriptor = descriptor
        super().__init__()

    def _init_schema(self) -> None:
        self.schema = self._descriptor["schema"].model_copy(deep=True)

    def _identity(self, context: ToolExecutionContext) -> InvocationIdentity:
        identity = context.invocation
        if (
            identity is None
            or identity.plugin_id != self._owner.plugin_id
            or identity.connection_id != self._owner.connection.connection_id
        ):
            raise PermissionError("Plugin tool invocation requires the original host identity")
        return identity

    async def _call(
        self, method: str, value: ToolResult | dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult:
        result = await self._owner.invoke(
            self._descriptor["target"], method, value, context,
            identity=self._identity(context), timeout=self.get_schema().timeout,
        )
        if not isinstance(result, ToolResult):
            raise ValueError("Malformed worker tool result")
        return result

    async def execute(
        self, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult:
        return await self._call("execute", parameters, context)

    async def validate_invocation(
        self, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> tuple[bool, str | None]:
        valid, reason = await self._owner.invoke(
            self._descriptor["target"], "validate_parameters", parameters,
            identity=self._identity(context),
        )
        if type(valid) is not bool or (reason is not None and not isinstance(reason, str)):
            raise ValueError("Malformed tool validation result")
        return valid, reason

    async def after_execution(
        self, result: ToolResult, context: ToolExecutionContext
    ) -> ToolResult:
        return await self._call("after_execution", result, context)

    async def clear_user_content(self) -> None:
        await self._owner.invoke(self._descriptor["target"], "clear_user_content")


def tool_proxy_type(owner: Any, descriptor: dict[str, Any]) -> type[Tool]:
    class ConnectionTool(ProcessTool):
        def __init__(self) -> None:
            super().__init__(owner, descriptor)

    ConnectionTool.__name__ = "ProcessTool_" + descriptor["schema"].name
    return ConnectionTool


class ChannelProxy(Channel[DeliveryContent]):
    def __init__(self, owner: Any, descriptor: dict[str, Any]) -> None:
        self.owner, self.descriptor = owner, descriptor
        for name, value in descriptor.items():
            if name != "channel_type":
                setattr(self, name, value)

    @property
    def channel_type(self) -> str:
        return f"{self.owner.connection.connection_id}:{self.descriptor['channel_type']}"

    def _worker_value(self, value: Any, field: str = "channel_type") -> Any:
        if getattr(value, field) != self.channel_type:
            raise PermissionError("Outbound channel value belongs to another connection")
        return replace(value, **{field: self.descriptor["channel_type"]})

    async def start(self) -> None:
        await self.owner.start_channel()

    async def stop(self) -> None:
        self.owner._channel_active = False
        await self.owner.invoke("channel", "stop")

    async def send_typing_indicator(self, target: Any) -> None:
        await self.owner.invoke("channel", "send_typing_indicator", self._worker_value(target))

    async def deliver(self, target: ChannelTarget, content: DeliveryContent) -> DeliveryReceipt:
        receipt = await self.owner.invoke("channel", "deliver", self._worker_value(target), content.outbound())
        if not isinstance(receipt, DeliveryReceipt) or not receipt.matches(
            channel_id=self.descriptor["channel_type"], session_id=target.magi_session_id,
            delivery_id=content.delivery_id,
        ):
            raise ValueError("Channel receipt does not identify the requested delivery")
        return replace(receipt, channel_id=self.channel_type)

    async def deliver_chunk(self, target: Any, chunk: Any) -> None:
        await self.owner.invoke("channel", "deliver_chunk", self._worker_value(target), chunk)

    async def revise(self, receipt: DeliveryReceipt, new_content: DeliveryContent) -> DeliveryReceipt:
        if not receipt.external_message_id:
            raise ValueError("A channel revision requires a provider message identity")
        result = await self.owner.invoke(
            "channel", "revise", self._worker_value(receipt, "channel_id"), new_content.outbound()
        )
        if not isinstance(result, DeliveryReceipt) or (
            result.external_message_id != receipt.external_message_id
            or not result.matches(
                channel_id=self.descriptor["channel_type"], session_id=receipt.magi_session_id,
                delivery_id=new_content.delivery_id,
            )
        ):
            raise ValueError("Channel revision does not identify the requested message")
        return replace(result, channel_id=self.channel_type)

    async def retract(self, receipt: Any) -> None:
        await self.owner.invoke("channel", "retract", self._worker_value(receipt, "channel_id"))

    async def deliver_control_request(self, target: Any, request: Any) -> None:
        await self.owner.invoke(
            "channel", "deliver_control_request", self._worker_value(target), request
        )

    def bind_session_mapper(self, session_mapper: Any) -> None:
        self.owner.bind_channel_port("session_mapper", session_mapper)

    def bind_message_dispatcher(self, dispatcher: Any) -> None:
        self.owner.bind_channel_port("message_dispatcher", dispatcher)

    def bind_attachment_store(self, attachment_store: Any) -> None:
        self.owner.bind_channel_port("attachment_store", attachment_store)

    def bind_control_port(self, control_port: Any) -> None:
        self.owner.bind_channel_port("control_port", control_port)

    @asynccontextmanager
    async def inbound_clear_boundary(self, request: Any) -> Any:
        boundary_id = uuid.uuid4().hex
        await self.owner.request(
            "channel_boundary",
            {"enter": True, "boundary_id": boundary_id, "request": self._worker_value(request)},
        )
        try:
            yield
        finally:
            await self.owner.request(
                "channel_boundary", {"enter": False, "boundary_id": boundary_id}
            )


class AudioChannelProxy(AudioOutputChannel):
    """Connection-scoped audio calls with no messaging callbacks or retry loop."""

    def __init__(self, owner: Any, descriptor: dict[str, Any]) -> None:
        self.owner = owner
        self._local_type = str(descriptor["channel_type"])
        self._generation = 0

    @property
    def channel_type(self) -> str:
        return f"{self.owner.connection.connection_id}:{self._local_type}"

    def _target(self, target: AudioOutputTarget) -> AudioOutputTarget:
        if target.channel_type != self.channel_type:
            raise PermissionError("Audio target belongs to another connection")
        return replace(target, channel_type=self._local_type)

    async def list_targets(self) -> tuple[AudioTargetInfo, ...]:
        generation = self._generation
        values = await self.owner.invoke("channel", "list_targets")
        if generation != self._generation:
            raise RuntimeError("Audio discovery arrived after the connection was stopped")
        if not isinstance(values, (list, tuple)) or len(values) > 256:
            raise ValueError("Audio discovery must contain at most 256 targets")
        targets = []
        seen = set()
        for value in values:
            if not isinstance(value, AudioTargetInfo) or value.target.channel_type != self._local_type:
                raise ValueError("Audio discovery returned an unrelated endpoint")
            if value.target.target_id in seen:
                raise ValueError("Audio discovery returned duplicate endpoints")
            seen.add(value.target.target_id)
            targets.append(replace(value, target=replace(value.target, channel_type=self.channel_type)))
        return tuple(targets)

    def _receipt(self, receipt: AudioPlaybackReceipt) -> AudioPlaybackReceipt:
        return replace(receipt, target=self._target(receipt.target))

    def _result(
        self, value: object, target: AudioOutputTarget, request_id: str,
        generation: int, playback_id: str | None = None,
    ) -> AudioPlaybackReceipt:
        if generation != self._generation:
            raise RuntimeError("Audio result arrived after its connection was cleared or stopped")
        if (
            not isinstance(value, AudioPlaybackReceipt)
            or value.target != self._target(target)
            or value.request_id != request_id
            or (playback_id is not None and value.playback_id != playback_id)
        ):
            raise ValueError("Audio channel returned an unrelated playback receipt")
        return replace(value, target=target)

    async def start(self) -> None:
        await self.owner.invoke("channel", "start")

    async def stop(self) -> None:
        self._generation += 1
        await self.owner.invoke("channel", "stop")

    async def play_audio(
        self, target: AudioOutputTarget, clip: AudioClip, request_id: str,
    ) -> AudioPlaybackReceipt:
        generation = self._generation
        value = await self.owner.invoke("channel", "play_audio", self._target(target), clip, request_id)
        return self._result(value, target, request_id, generation)

    async def get_playback(self, receipt: AudioPlaybackReceipt) -> AudioPlaybackReceipt:
        generation = self._generation
        value = await self.owner.invoke("channel", "get_playback", self._receipt(receipt))
        return self._result(value, receipt.target, receipt.request_id, generation, receipt.playback_id)

    async def stop_playback(self, receipt: AudioPlaybackReceipt) -> AudioPlaybackReceipt:
        generation = self._generation
        value = await self.owner.invoke("channel", "stop_playback", self._receipt(receipt))
        return self._result(value, receipt.target, receipt.request_id, generation, receipt.playback_id)

    async def clear_audio(self) -> None:
        self._generation += 1
        await self.owner.invoke("channel", "clear_audio")


class IngressProxy:
    def __init__(self, owner: Any, target: str) -> None:
        self.owner, self.target = owner, target

    async def handle_event(self, event: Any, payload: dict[str, Any]) -> None:
        from magi_plugin_sdk.worker_values import WorkerIngressRecord

        record = WorkerIngressRecord(
            **{name: getattr(event, name) for name in WorkerIngressRecord.__dataclass_fields__}
        )
        await self.owner.invoke(self.target, "handle_event", record, payload)


class WebSearchProviderProxy:
    def __init__(self, owner: Any, descriptor: dict[str, Any]) -> None:
        self.owner, self.descriptor = owner, descriptor
        self.name = descriptor["id"]
        self.display_name = descriptor["display_name"]

    def is_ready(self) -> bool:
        return bool(self.descriptor["ready"] and self.owner.diagnostics["healthy"])

    async def execute(self, request: WebSearchRequest) -> WebSearchResult:
        result = await self.owner.invoke(self.descriptor["target"], "execute", request)
        if not isinstance(result, WebSearchResult):
            raise ValueError("Invalid search provider response")
        return result


class ProtocolProviderProxy:
    def __init__(self, owner: Any, descriptor: dict[str, Any]) -> None:
        self.owner, self.descriptor = owner, descriptor

    async def invoke(self, request: Any) -> Any:
        return await self.owner.invoke(
            self.descriptor["target"], "invoke", request, identity=request.identity
        )

    def stream(self, request: Any) -> Any:
        timeout = getattr(request, "timeout_seconds", None)
        return self.owner.iter_stream(
            self.descriptor["target"], request, identity=request.identity, timeout=timeout
        )

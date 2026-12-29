"""Bind image generation to one provider, workspace and authorized set of references."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices, GeneratedImages
from magi_plugin_sdk.image_generation import (
    ImageGenAuthError, ImageGenerationRequest, ImageGenerationResponse, ImageGenProviderError,
    ImageGenRateLimitError,
)

from magi.config import get_config
from magi.config.loader import get_llm_provider_registry_file
from magi.config.llm_registry import LLMProviderRegistryModel, load_llm_provider_registry
from magi.config.models import LLMProviderSettings, LLMScenario
from magi.core.tool_capabilities import ImageGenPort
from magi.core.tool_context import ToolExecutionContext
from magi.llm.image_generation.base import ImageGenerationAdapter
from magi.runtime_trace.work_attribution import AuxiliaryDispatch
from magi.utils.workspace_access import workspace_error

from .attachment_read import AttachmentReader
from .image_artifacts import persist_images, read_references

if TYPE_CHECKING:
    from .invocation_context import InvocationScope

logger = logging.getLogger(__name__)


@dataclass(frozen=True, repr=False)
class ImageTarget:
    provider_id: str
    model: str
    settings: LLMProviderSettings
    proxy_url: str | None

    @property
    def timeout(self) -> int:
        return self.settings.services.image_generation.timeout


def image_target() -> ImageTarget | None:
    """Read the active configuration through its revision-aware owner."""
    config = get_config()
    selection = config.llm.selections.get(LLMScenario.IMAGE_GENERATION.value)
    if not selection or not selection.model:
        return None
    settings = config.llm.providers.get(selection.provider_id)
    if not settings or not settings.enabled or not settings.services.image_generation.enabled:
        return None
    return ImageTarget(
        selection.provider_id, selection.model, settings.model_copy(deep=True), config.network.proxy_url(),
    )


async def _attempt(
    adapter: ImageGenerationAdapter, request: ImageGenerationRequest, port: ImageGenPort,
    host: ToolExecutionContext, attempt: int,
) -> ImageGenerationResponse:
    dispatch = AuxiliaryDispatch(attempt)
    result = None
    error = None
    try:
        result = await adapter.generate(request)
        return result
    except BaseException as exc:
        error = type(exc).__name__
        raise
    finally:
        try:
            billing = dict(adapter.billing_context or {})
            usage = result.raw_metadata.get("usage") if result else None
            count = len(result.images) if result else 0
            await port.publish_usage_span(
                provider=billing.pop("provider", None) or adapter.provider_id,
                model=result.model if result else request.model,
                request_kind="image_generation", success=bool(count), dispatch=dispatch,
                image_count=count, usage_available=bool(usage or count),
                prompt_tokens=(usage or {}).get("input_tokens", 0),
                completion_tokens=(usage or {}).get("output_tokens", 0),
                billing={**billing, "requested_at": dispatch.started_at, "media_usage": usage,
                         "image_size": request.size, "input_image_count": len(request.reference_images or [])},
                error=error,
                event_context={
                    "agent_id": "image_generation_tool", "session_id": host.caller_session_id or None,
                    "turn_id": host.env_vars.get("turn_id"),
                },
            )
        except Exception:
            logger.warning("Image usage publication failed", exc_info=True)


async def _generate(
    host: ToolExecutionContext, port: ImageGenPort, target: ImageTarget, workspace: str,
    parameters: dict[str, Any], reader: AttachmentReader | None,
) -> GeneratedImages:
    if not (target.settings.api_key or target.settings.services.image_generation.api_key):
        raise ImageGenAuthError("Image generation requires provider credentials.")
    references = await read_references(reader, tuple(parameters.get("reference_attachment_ids", ())))
    registry = await asyncio.to_thread(
        load_llm_provider_registry, get_llm_provider_registry_file(), fallback=LLMProviderRegistryModel(),
    )
    adapter: ImageGenerationAdapter = port.create_adapter(
        provider_id=target.provider_id, provider_settings=target.settings, model=target.model,
        registry=registry, timeout=target.timeout, proxy_url=target.proxy_url,
    )
    try:
        sizes = adapter.capability.supported_sizes
        request = ImageGenerationRequest(
            prompt=parameters["prompt"].strip(), model=target.model,
            size=parameters.get("size", "").strip() or (sizes[0] if sizes else "1024x1024"),
            quality=parameters.get("quality", "auto"), reference_images=references or None,
        )
        for attempt in (1, 2):
            if host.before_dispatch is not None:
                await host.before_dispatch()
            if target != image_target() or workspace_error("image-generation", {}, workspace):
                raise PermissionError("Image provider or destination changed.")
            try:
                result = await _attempt(adapter, request, port, host, attempt)
                break
            except ImageGenRateLimitError:
                if attempt == 2:
                    raise
                await asyncio.sleep(1)
    finally:
        try:
            await adapter.aclose()
        except Exception:
            logger.warning("Image adapter cleanup failed", exc_info=True)
    if not result.images:
        raise ImageGenProviderError("The image provider returned no images.")
    try:
        return await persist_images(result, host, workspace, target.proxy_url)
    except Exception as exc:
        raise ImageGenProviderError(
            "The provider generated images but delivery failed.", code="image_delivery_failed",
        ) from exc


def image_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    target = image_target()
    port = host.capabilities.image_gen if host.capabilities else None
    workspace = host.workspace
    if not workspace or port is None or target is None:
        return CapabilityServices()
    reader = AttachmentReader.from_host(host)
    payload = deepcopy(parameters)

    async def generate() -> GeneratedImages:
        return await _generate(host, port, target, workspace, payload, reader)

    return CapabilityServices(generate_images=scope.once(generate))

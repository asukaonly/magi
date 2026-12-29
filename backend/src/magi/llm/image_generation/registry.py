"""Protocol registry for image generation adapters."""

from __future__ import annotations

from typing import Protocol

from magi_plugin_sdk.image_generation import ImageGenerationCapability

from .base import ImageGenerationAdapter
from .providers.dashscope_image import DashScopeImageAdapter
from .providers.gemini_image import GeminiImageAdapter
from .providers.minimax_image import MiniMaxImageAdapter
from .providers.openai_images import OpenAIImagesAdapter
from .providers.zai_images import ZAIImagesAdapter


class ImageAdapterFactory(Protocol):
    """Constructor shared by registered native transports."""

    def __call__(
        self, *, provider_id: str, api_key: str, model: str, base_url: str | None,
        timeout: int, proxy_url: str | None, capability: ImageGenerationCapability,
    ) -> ImageGenerationAdapter: ...


_PROTOCOL_REGISTRY: dict[str, ImageAdapterFactory] = {
    "dashscope_multimodal_image": DashScopeImageAdapter,
    "gemini_interactions": GeminiImageAdapter,
    "minimax_image": MiniMaxImageAdapter,
    "openai_images": OpenAIImagesAdapter,
    "zai_images": ZAIImagesAdapter,
}


def get_image_generation_factory(
    protocol: str,
) -> ImageAdapterFactory | None:
    """Return the adapter class registered for a native image protocol."""
    return _PROTOCOL_REGISTRY.get(str(protocol or "").strip().lower())


def is_registered_image_generation_protocol(protocol: str) -> bool:
    """Return whether a native image protocol has an implementation."""
    return get_image_generation_factory(protocol) is not None


def registered_image_generation_protocols() -> list[str]:
    """Return implemented native image generation protocols."""
    return sorted(_PROTOCOL_REGISTRY)


__all__ = [
    "get_image_generation_factory",
    "is_registered_image_generation_protocol",
    "registered_image_generation_protocols",
]

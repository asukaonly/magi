"""Tests for OpenAI-compatible image generation adapter."""

from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from openai.types.images_response import ImagesResponse

from magi_plugin_sdk.image_generation import (
    ImageGenInvalidParameterError,
    ImageGenRateLimitError,
    ImageGenerationCapability,
    ImageGenerationRequest,
    ImageGenerationResponse,
    ImageArtifact,
)
from magi.llm.image_generation.factory import create_image_generation_adapter
from magi.llm.image_generation.providers.openai_images import OpenAIImagesAdapter
from magi.llm.image_generation.providers.minimax_image import MiniMaxImageAdapter
from magi.config.llm_registry_models import (
    LLMImageGenerationModelMetaModel,
    LLMProviderMetaModel,
    LLMProviderRegistryModel,
)
from magi.config.models import LLMProvider, LLMProviderSettings


def test_generation_is_only_available_through_the_image_adapter() -> None:
    from magi.llm.base import LLMAdapter
    from magi.llm.openai import OpenAIAdapter

    for model in (LLMAdapter, OpenAIAdapter):
        assert not hasattr(model, "generate_image")
    assert callable(OpenAIImagesAdapter.generate)


class _FakeImagesClient:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.payload: dict[str, object] | None = None

    async def generate(self, **payload):
        self.payload = dict(payload)
        if self.error is not None:
            raise self.error
        return self.response


class _ProviderError(Exception):
    def __init__(self, message: str, *, status_code: int, code: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _adapter(model: str = "gpt-image-1") -> OpenAIImagesAdapter:
    return OpenAIImagesAdapter(
        provider_id="openai",
        api_key="test-key",
        base_url="https://image.invalid/v1",
        model=model,
        capability=ImageGenerationCapability(
            supported_sizes=["1024x1024", "1536x1024", "1024x1536"],
            supported_qualities=["auto", "high", "medium", "low"],
            max_n=1,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider_id,provider_type,model,protocol,adapter_type",
    [
        ("openai", LLMProvider.OPENAI, "gpt-image-1", "openai_images", OpenAIImagesAdapter),
        ("minimax", LLMProvider.MINIMAX, "image-01", "minimax_image", MiniMaxImageAdapter),
    ],
)
@pytest.mark.parametrize("inherit", [True, False])
async def test_image_factory_selects_protocol_and_image_specific_settings(
    inherit,
    provider_id,
    provider_type,
    model,
    protocol,
    adapter_type,
):
    registry = LLMProviderRegistryModel(
        providers=[
            LLMProviderMetaModel(
                id=provider_id,
                image_generation_models=[
                    LLMImageGenerationModelMetaModel(
                        id=model,
                        native_protocol=protocol,
                        supported_sizes=["1024x1024"],
                    )
                ],
            )
        ]
    )
    provider = LLMProviderSettings(
        provider_type=provider_type, api_key="chat-key", base_url="https://chat.example.com/v1"
    )
    provider.services.image_generation.enabled = True
    provider.services.image_generation.api_key = "  " if inherit else "image-key"
    provider.services.image_generation.base_url = "  " if inherit else "https://images.example.com/v1"
    key = "chat-key" if inherit else "image-key"
    endpoint = "https://chat.example.com/v1" if inherit else "https://images.example.com/v1"
    provider.services.image_generation.timeout = 222
    adapter = create_image_generation_adapter(
        provider_id=provider_id,
        provider_settings=provider,
        model=model,
        registry=registry,
        timeout=180,
    )
    try:
        assert isinstance(adapter, adapter_type)
        assert adapter._model == model
        assert adapter._timeout == 222
        assert adapter.capability.supported_sizes == ["1024x1024"]
        if isinstance(adapter, OpenAIImagesAdapter):
            assert str(adapter._client.base_url).rstrip("/") == endpoint
            assert adapter._client.api_key == key
        else:
            assert adapter._base_url == endpoint
            assert adapter._api_key == key
    finally:
        await adapter.aclose()


@pytest.mark.asyncio
async def test_openai_images_adapter_sends_unified_payload() -> None:
    image_data = base64.b64encode(b"fake-image").decode("ascii")
    fake_images = _FakeImagesClient(
        response=ImagesResponse(
            created=1,
            data=[{"b64_json": image_data, "revised_prompt": "a brighter prompt"}],
            usage={"input_tokens": 100, "output_tokens": 1000, "total_tokens": 1100,
                   "input_tokens_details": {"text_tokens": 80, "image_tokens": 20}},
        )
    )
    adapter = _adapter()
    adapter._client = SimpleNamespace(images=fake_images)

    response = await adapter.generate(
        ImageGenerationRequest(
            prompt="draw a quiet city",
            model="gpt-image-1",
            size="1536x1024",
            quality="high",
        )
    )

    assert fake_images.payload == {
        "model": "gpt-image-1",
        "prompt": "draw a quiet city",
        "n": 1,
        "size": "1536x1024",
        "quality": "high",
    }
    assert isinstance(response, ImageGenerationResponse)
    assert isinstance(response.images[0], ImageArtifact)
    assert response.images[0].b64 == image_data
    assert response.images[0].revised_prompt == "a brighter prompt"
    assert response.raw_metadata["usage"]["text_input_tokens"] == 80
    assert response.raw_metadata["usage"]["image_input_tokens"] == 20
    assert response.raw_metadata["usage"]["image_output_tokens"] == 1000


@pytest.mark.asyncio
async def test_openai_images_adapter_maps_dalle_quality() -> None:
    fake_images = _FakeImagesClient(response=SimpleNamespace(data=[]))
    adapter = _adapter(model="dall-e-3")
    adapter._client = SimpleNamespace(images=fake_images)

    await adapter.generate(
        ImageGenerationRequest(
            prompt="draw a poster",
            model="dall-e-3",
            size="1024x1024",
            quality="high",
        )
    )

    assert fake_images.payload is not None
    assert fake_images.payload["quality"] == "hd"


def test_openai_images_adapter_rejects_unsupported_size() -> None:
    adapter = _adapter()

    with pytest.raises(ImageGenInvalidParameterError) as exc_info:
        adapter._build_request_kwargs(
            ImageGenerationRequest(
                prompt="draw a room",
                model="gpt-image-1",
                size="512x512",
            )
        )

    assert exc_info.value.field == "size"
    assert "1024x1024" in exc_info.value.allowed_values


@pytest.mark.asyncio
async def test_openai_images_adapter_translates_rate_limit() -> None:
    fake_images = _FakeImagesClient(
        error=_ProviderError("rate limit", status_code=429, code="rate_limit_exceeded")
    )
    adapter = _adapter()
    adapter._client = SimpleNamespace(images=fake_images)

    with pytest.raises(ImageGenRateLimitError):
        await adapter.generate(
            ImageGenerationRequest(
                prompt="draw a room",
                model="gpt-image-1",
                size="1024x1024",
            )
        )


@pytest.mark.asyncio
async def test_image_routing_requires_a_registry_or_explicit_service_endpoint(monkeypatch):
    from magi.llm.image_generation.factory import is_image_generation_supported

    monkeypatch.setenv("OPENAI_BASE_URL", "https://unexpected.invalid/v1")
    meta = LLMProviderMetaModel(
        id="openai", default_base_url="https://catalog.invalid/v1",
        image_generation_models=[LLMImageGenerationModelMetaModel(id="photo", native_protocol="openai_images")],
    )
    provider = LLMProviderSettings(provider_type="openai", api_key="image-key")
    provider.services.chat.base_url = "https://chat-only.invalid/v1"
    provider.services.image_generation.enabled = True
    params = dict(
        provider_id="work", provider_settings=provider, model="photo",
        registry=LLMProviderRegistryModel(providers=[meta]),
    )
    adapter = create_image_generation_adapter(**params, timeout=20)
    try:
        assert str(adapter._client.base_url).rstrip("/") == meta.default_base_url
        assert adapter.billing_context["endpoint_host"] == "catalog.invalid"
        assert not adapter._http_client.follow_redirects
    finally:
        await adapter.aclose()

    meta.default_base_url = None
    assert not is_image_generation_supported(**params)
    with pytest.raises(ImageGenInvalidParameterError, match="base URL"):
        create_image_generation_adapter(**params, timeout=20)

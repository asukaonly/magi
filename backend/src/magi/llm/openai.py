"""
LLMAdapter - OpenAI Implementation
"""

from typing import Optional, Dict, Any, AsyncIterator
from contextlib import aclosing
import math

from .openai_transport import create_completion

import httpx
from openai import AsyncOpenAI
from .base import LLMAdapter
from .embeddings import EmbeddingBatch


class OpenAIAdapter(LLMAdapter):
    """
    OpenAI API Adapter

    Supported models:
    - GPT-4
    - GPT-4 Turbo
    - GPT-3.5 Turbo
    - Embeddings (text-embedding-3-small, text-embedding-3-large)
    """

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4",
        provider: str = "openai",
        base_url: Optional[str] = None,
        provider_plan: Optional[str] = None,
        provider_instance_id: Optional[str] = None,
        timeout: int = 60,
        embedding_dimension: Optional[int] = None,
        proxy_url: Optional[str] = None,
    ):
        """
        Initialize OpenAIAdapter

        Args:
            api_key: OpenAI API key
            model: Model name
            base_url: Custom API endpoint (optional, for proxy or relay service)
            timeout: Request timeout in seconds
            proxy_url: HTTP/SOCKS5 proxy URL (optional). When omitted, connects directly.
        """
        self._model = model
        self._timeout = timeout
        self._provider = provider.lower()
        self._provider_plan = provider_plan
        self._provider_instance_id = provider_instance_id
        self._embedding_dimension = (
            int(embedding_dimension) if embedding_dimension is not None else None
        )

        api_endpoint = base_url
        self._base_url = api_endpoint
        keyless_custom_endpoint = not api_key and self._provider == "custom" and bool(api_endpoint)

        async def remove_authorization_header(request: httpx.Request) -> None:
            request.headers.pop("authorization", None)

        # Always ignore system proxy; use explicit proxy_url when configured.
        http_client = httpx.AsyncClient(
            proxy=proxy_url,
            trust_env=False,
            event_hooks=(
                {"request": [remove_authorization_header]} if keyless_custom_endpoint else None
            ),
        )

        client_kwargs: Dict[str, Any] = {
            "api_key": api_key or "magi-keyless-custom",
            "timeout": timeout,
            "max_retries": 0,
            "http_client": http_client,
        }
        if api_endpoint:
            client_kwargs["base_url"] = api_endpoint

        self._client = AsyncOpenAI(**client_kwargs)

    async def generate(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        system_prompt: Optional[str] = None,
        json_mode: bool = False,
        **kwargs,
    ) -> str:
        """
        Generate text (non-streaming)

        Args:
            prompt: Input prompt
            max_tokens: Maximum tokens
            temperature: Temperature parameter
            system_prompt: System prompt (optional)
            json_mode: Whether to enable JSON mode (force valid JSON response)
            **kwargs: Other parameters (passed to OpenAI API)

        Returns:
            Generated text
        """
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        # JSON mode: Force valid JSON response
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        response = await create_completion(
            self._client, provider=self.provider_name,
            model=self._model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            **kwargs,
        )

        if not response.choices:
            return ""
        return response.choices[0].message.content or ""

    async def generate_stream(
        self, prompt: str, max_tokens: Optional[int] = None, temperature: float = 0.7, **kwargs
    ) -> AsyncIterator[str]:
        """
        Generate text (streaming)

        Args:
            prompt: Input prompt
            max_tokens: Maximum tokens
            temperature: Temperature parameter
            **kwargs: Other parameters

        Yields:
            Text chunks
        """
        stream = await create_completion(
            self._client, provider=self.provider_name,
            model=self._model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
            **kwargs,
        )

        async with aclosing(stream):
            async for chunk in stream:
                # Some OpenAI-compatible providers emit chunks with an empty
                # ``choices`` list — e.g. a final usage-only chunk (when
                # stream_options.include_usage is set) or a keep-alive. Skip them
                # instead of indexing ``[0]`` (which would IndexError).
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    yield delta.content

    async def chat(
        self,
        messages: list[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        """
        Chat generation (non-streaming)

        Args:
            messages: Chat history
            max_tokens: Maximum tokens
            temperature: Temperature parameter
            **kwargs: Other parameters

        Returns:
            Assistant response
        """
        response = await create_completion(
            self._client, provider=self.provider_name,
            model=self._model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            **kwargs,
        )

        if not response.choices:
            return ""
        return response.choices[0].message.content or ""

    async def chat_stream(
        self,
        messages: list[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        """
        Chat generation (streaming)

        Args:
            messages: Chat history
            max_tokens: Maximum tokens
            temperature: Temperature parameter
            **kwargs: Other parameters

        Yields:
            Text chunks
        """
        stream = await create_completion(
            self._client, provider=self.provider_name,
            model=self._model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
            **kwargs,
        )

        async with aclosing(stream):
            async for chunk in stream:
                # Some OpenAI-compatible providers emit chunks with an empty
                # ``choices`` list — e.g. a final usage-only chunk (when
                # stream_options.include_usage is set) or a keep-alive. Skip them
                # instead of indexing ``[0]`` (which would IndexError).
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    yield delta.content

    @property
    def model_name(self) -> str:
        """Get model name"""
        return self._model

    @property
    def provider_name(self) -> str:
        """Get provider name"""
        return self._provider

    @property
    def provider_plan(self) -> Optional[str]:
        """Get provider plan id."""
        return self._provider_plan

    @property
    def provider_instance_id(self) -> Optional[str]:
        """Get the configured provider instance id."""
        return self._provider_instance_id

    @property
    def base_url(self) -> Optional[str]:
        """Get the configured API base URL."""
        return self._base_url

    async def request_embeddings(self, texts: list[str]) -> EmbeddingBatch:
        """Submit a single request and associate every vector with its provider index."""
        if not texts or any(not text.strip() for text in texts):
            raise ValueError("Embedding inputs must be nonblank")
        payload: dict[str, Any] = {
            "model": self.model_name,
            "input": texts[0] if len(texts) == 1 else texts,
        }
        if self._embedding_dimension is not None:
            payload["dimensions"] = self._embedding_dimension
        response = await self._client.embeddings.create(**payload)
        count = getattr(getattr(response, "usage", None), "prompt_tokens", None)
        tokens = count if type(count) is int and count >= 0 else None
        invalid = EmbeddingBatch([], tokens)
        rows = getattr(response, "data", None)
        if not isinstance(rows, list) or len(rows) != len(texts):
            return invalid

        vectors: dict[int, list[float]] = {}
        width = self._embedding_dimension
        for row in rows:
            index = getattr(row, "index", None)
            vector = getattr(row, "embedding", None)
            if type(index) is not int or index < 0 or index >= len(texts) or index in vectors:
                return invalid
            if not isinstance(vector, list) or not vector:
                return invalid
            if width is None:
                width = len(vector)
            if len(vector) != width or not all(
                type(value) in (float, int) and math.isfinite(value) for value in vector
            ):
                return invalid
            vectors[index] = vector
        return EmbeddingBatch([vectors[i] for i in range(len(texts))], tokens)

    @property
    def embedding_dimension(self) -> int | None:
        """Use the configured projection width before any known model default."""
        if self._embedding_dimension is not None:
            return self._embedding_dimension
        dimensions = {
            "text-embedding-3-small": 1536,
            "text-embedding-3-large": 3072,
            "text-embedding-ada-002": 1536,
        }
        return dimensions.get(self.model_name)

    async def generate_image(
        self,
        prompt: str,
        *,
        model: Optional[str] = None,
        size: str = "1024x1024",
        quality: str = "auto",
        n: int = 1,
    ) -> Optional[Dict[str, Any]]:
        """Generate images via OpenAI-compatible Images API.

        Returns:
            Dict with ``images`` list containing base64-encoded image data.
        """
        import logging

        logger = logging.getLogger(__name__)

        image_model = model or self._model
        try:
            response = await self._client.images.generate(
                model=image_model,
                prompt=prompt,
                n=n,
                size=size,
                quality=quality,
            )
            images = []
            for item in response.data:
                entry: Dict[str, Any] = {}
                if getattr(item, "b64_json", None):
                    entry["b64_json"] = item.b64_json
                if getattr(item, "url", None):
                    entry["url"] = item.url
                if getattr(item, "revised_prompt", None):
                    entry["revised_prompt"] = item.revised_prompt
                images.append(entry)
            return {"images": images, "model": image_model}
        except Exception as e:
            logger.error("Image generation failed: %s", e)
            raise

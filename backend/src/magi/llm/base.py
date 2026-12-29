"""
LLM Adapter - Abstract base class
"""

from abc import ABC, abstractmethod
from .model_context import ModelContextProfile
from typing import Optional, Dict, AsyncIterator


class LLMAdapter(ABC):
    """
    LLM Adapter abstract base class

    Defines a unified LLM invocation interface, supporting multiple LLM providers:
    - OpenAI (GPT-4, GPT-3.5)
    - Anthropic (Claude)
    - Local models (Llama.cpp)
    """

    model_context: ModelContextProfile | None = None
    _provider_instance_id: str | None = None

    @abstractmethod
    async def generate(
        self, prompt: str, max_tokens: Optional[int] = None, temperature: float = 0.7, **kwargs
    ) -> str:
        """
        Generate text (non-streaming)

        Args:
            prompt: Input prompt
            max_tokens: Maximum token count
            temperature: Temperature parameter (0.0-2.0)
            **kwargs: Additional parameters

        Returns:
            str: Generated text
        """
        pass

    @abstractmethod
    def generate_stream(
        self, prompt: str, max_tokens: Optional[int] = None, temperature: float = 0.7, **kwargs
    ) -> AsyncIterator[str]:
        """
        Generate text (streaming)

        Args:
            prompt: Input prompt
            max_tokens: Maximum token count
            temperature: Temperature parameter (0.0-2.0)
            **kwargs: Additional parameters

        Yields:
            str: Generated text chunks
        """
        pass

    @abstractmethod
    async def chat(
        self,
        messages: list[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        """
        Dialogue generation (non-streaming)

        Args:
            messages: Dialogue history [{"role": "user", "content": "..."}, ...]
            max_tokens: Maximum token count
            temperature: Temperature parameter (0.0-2.0)
            **kwargs: Additional parameters

        Returns:
            str: Assistant's response
        """
        pass

    @abstractmethod
    def chat_stream(
        self,
        messages: list[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        """
        Dialogue generation (streaming)

        Args:
            messages: Dialogue history
            max_tokens: Maximum token count
            temperature: Temperature parameter (0.0-2.0)
            **kwargs: Additional parameters

        Yields:
            str: Generated text chunks
        """
        pass

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Get model name"""
        pass

    @property
    def base_url(self) -> Optional[str]:
        """Get the adapter base URL, if one was configured."""
        return None

    @property
    def provider_name(self) -> str:
        """Get provider name (defaults to inferring from class name)"""
        return self.__class__.__name__.replace("Adapter", "").lower()

    @property
    def provider_plan(self) -> Optional[str]:
        """Get provider plan id, if one is active."""
        return None

    @property
    def provider_instance_id(self) -> Optional[str]:
        """Get the configured provider instance id, if available."""
        return self._provider_instance_id

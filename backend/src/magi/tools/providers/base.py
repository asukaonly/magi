"""Contract for center-managed information providers."""

from abc import ABC, abstractmethod
from typing import Any

from magi.config import models


class Provider(ABC):
    """A host transport receives a validated request and its own provider settings."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable identifier for configuration and selection."""

    @property
    @abstractmethod
    def display_name(self) -> str:
        """Human-readable provider name."""

    @abstractmethod
    def is_ready(self, config: models.ProviderConfig) -> bool:
        """Check the current credentials and endpoint."""

    @abstractmethod
    async def execute(self, params: dict[str, Any], config: models.ProviderConfig) -> dict[str, Any]:
        """Run one bounded provider attempt and return normalized data."""

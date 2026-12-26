"""Conversation language belongs to the center, independent of request UI locale."""

from __future__ import annotations

from dataclasses import dataclass

from ..config.loader import get_user_preference
from ..i18n import CommunicationLanguage, app_language_code, catalog_reply_locale, get_preferred_language
from .loader import PersonalityConfig


@dataclass(frozen=True, slots=True)
class ConversationLanguage:
    """Pin the authored presentation and default reply policy for a turn."""

    preference: CommunicationLanguage
    fallback: str

    @property
    def locale(self) -> str:
        """Choose the resource for names, introductions and unprompted speech."""
        return self.fallback if self.preference == "auto" else self.preference

    @classmethod
    def configured(cls) -> ConversationLanguage:
        """Ignore request headers, which describe the device's interface."""
        value = get_user_preference("communication_language", "auto")
        preference: CommunicationLanguage = value if value in ("zh", "en") else "auto"
        return cls(preference, app_language_code(get_preferred_language()))

    def catalog_locale(self, message: str) -> str:
        """Choose only the fixed receipts that cannot follow model instructions."""
        return catalog_reply_locale(message, fallback=self.fallback) if self.preference == "auto" else self.locale

    def project(self, config: PersonalityConfig) -> PersonalityConfig:
        return config.for_locale(self.locale)

"""Origin identity for delegated work across foreground and background runs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ChildOwner:
    user_id: str
    session_id: str
    run_id: str
    revision: int

    def __post_init__(self) -> None:
        if not all(isinstance(value, str) and value.strip() for value in (self.user_id, self.session_id, self.run_id)):
            raise ValueError("A child owner requires a user, session and parent run")
        if type(self.revision) is not int or self.revision < 0:
            raise ValueError("A child owner requires a nonnegative run revision")

    @classmethod
    def from_call(cls, scope: Mapping[str, str]) -> ChildOwner | None:
        """Only the explicit parent revision can access a delegated handle."""
        revision = scope.get("run_revision", "")
        if not revision.isascii() or not revision.isdecimal():
            return None
        try:
            return cls(scope["user_id"], scope["session_id"], scope["run_id"], int(revision))
        except (KeyError, ValueError):
            return None

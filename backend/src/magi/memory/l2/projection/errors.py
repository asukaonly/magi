"""Projection attempt ownership errors."""


class ProjectionAttemptFencedError(RuntimeError):
    """Raised when a durable projection attempt no longer owns its lease."""


class ProjectionInputsChangedError(RuntimeError):
    """Raised when a model response predates a correction or source withdrawal."""


__all__ = ["ProjectionAttemptFencedError", "ProjectionInputsChangedError"]

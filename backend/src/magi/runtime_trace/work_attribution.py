"""Attach task ownership to model requests without depending on the agent."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import time
from typing import Any
from uuid import uuid4


@dataclass(slots=True)
class ModelWork:
    root_kind: str
    root_id: str
    branch_id: str
    active: bool = True


_owner: ContextVar[ModelWork | None] = ContextVar("model_work_owner", default=None)


@contextmanager
def model_work_scope(owner: ModelWork | None) -> Iterator[None]:
    """Invalidate inherited copies when the admission ends."""
    token = _owner.set(owner)
    try:
        yield
    finally:
        if owner is not None:
            owner.active = False
        _owner.reset(token)


def mark_dispatch(context: dict[str, Any] | None) -> None:
    """Identify one adapter invocation after the queue and all dispatch gates."""
    if context is None:
        return
    for key in ("root_kind", "root_id", "branch_id"):
        context.pop(key, None)
    context["dispatch_id"] = uuid4().hex
    owner = _owner.get()
    if owner is not None and owner.active:
        context.update(root_kind=owner.root_kind, root_id=owner.root_id, branch_id=owner.branch_id)


@dataclass(frozen=True, slots=True)
class AuxiliaryDispatch:
    """Capture the task at the adapter boundary, never when a queued span is written."""

    attempt: int = 1
    started_at: float = field(default_factory=time.time, init=False)
    attributes: dict[str, Any] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        mark_dispatch(self.attributes)
        self.attributes["attempt"] = self.attempt

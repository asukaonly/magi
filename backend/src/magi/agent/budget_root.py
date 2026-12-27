"""Authority for a durable model and worker allowance."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class TaskBudgetRoot:
    """Identify the repository as well as the row, independently of trace lineage."""

    kind: Literal["chat", "background"]
    key: str

    def __post_init__(self) -> None:
        if self.kind not in ("chat", "background") or not isinstance(self.key, str) or not self.key.strip():
            raise ValueError("A durable task budget requires its owner and identity")

    @classmethod
    def from_references(cls, *, turn_id: str | None, task_id: str | None) -> TaskBudgetRoot | None:
        if turn_id is not None and task_id is not None:
            raise ValueError("A task cannot draw from two budgets")
        if turn_id is not None:
            return cls("chat", turn_id)
        if task_id is not None:
            return cls("background", task_id)
        return None

"""Observe novelty at the tool-batch boundary, independent of task completion."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterable

from .context_fingerprint import stable_hash
from .tool_metadata import ToolEffectClass

if TYPE_CHECKING:
    from .function_calling.types import ToolCallResult


@dataclass(frozen=True, slots=True)
class BatchProgress:
    """Counts refer to one complete batch, including duplicates within it."""

    observations: int
    novel: int
    unchanged: int
    waiting: bool


@dataclass(slots=True)
class ToolProgress:
    """Track target/result pairs since the last instruction or successful effect."""

    revision: int = 0
    unchanged: int = 0
    _seen: set[str] = field(default_factory=set, repr=False)

    def observe(self, results: Iterable[tuple[str, ToolCallResult]], *, revision: int) -> BatchProgress:
        """Observe a whole model decision once, regardless of its parallel fan-out."""
        if revision != self.revision:
            self.revision = revision
            self._reset()

        observed = novel = 0
        waiting = False
        for target, result in results:
            observed += 1
            metadata = result.effect_metadata
            if result.success and (metadata is None or metadata.effect_class is not ToolEffectClass.READ_ONLY):
                self._reset()
                novel += 1
                continue
            data = result.data
            if result.success and isinstance(data, dict):
                waiting |= (
                    data.get("retryable") is True
                    or str(data.get("status", "")).lower() in {"pending", "queued", "running", "in_progress", "processing"}
                )
            # A fresh call ID, duration or error description cannot establish progress.
            observation = (
                stable_hash([target, "read", data, result.model_text]) if result.success
                else stable_hash([target, "failure", result.error_code])
            )
            if observation not in self._seen:
                self._seen.add(observation)
                novel += 1
        if observed:
            self.unchanged = 0 if novel else self.unchanged + 1
        return BatchProgress(observed, novel, self.unchanged, waiting)

    def _reset(self) -> None:
        self.unchanged = 0
        self._seen.clear()

    def snapshot(self) -> ToolProgress:
        """Give each checkpoint and resumed attempt independent state."""
        return replace(self, _seen=self._seen.copy())

    def to_dict(self) -> dict[str, Any]:
        return {"revision": self.revision, "unchanged": self.unchanged, "seen": sorted(self._seen)}

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ToolProgress:
        return cls(revision=int(value["revision"]), unchanged=int(value["unchanged"]), _seen=set(value["seen"]))

"""Observe novelty at the tool-batch boundary, independent of task completion."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterable, Literal

from .context_fingerprint import stable_hash
from magi.tools.effect_ledger import ToolEffectReplayPolicy, ToolEffectState
from .tool_metadata import ToolEffectClass

if TYPE_CHECKING:
    from .function_calling.types import ToolCallResult


ProgressResponse = Literal["continue", "poll", "redirect", "finalize"]
_STATIC_REPEATS = 2
_TRANSIENT_REPEATS = 5
_POLL_NOTICE_INTERVAL = 9
_PENDING_STATES = frozenset({"pending", "queued", "running", "in_progress", "processing"})
_TRANSIENT = frozenset({
    "LLM_RATE_LIMIT", "RATE_LIMITED", "TIMEOUT", "TOOL_TIMEOUT", "TEMPORARILY_UNAVAILABLE", "WORKER_TIMEOUT",
})
_REVISITABLE = _TRANSIENT | {"NOT_FOUND", "FILE_NOT_FOUND"}
_TRANSPORT_FIELDS = frozenset({"request_id", "trace_id", "tool_call_id", "latency_ms"})


def _read_observation(value: Any) -> Any:
    """Ignore top-level request diagnostics without altering evidence sent to the model."""
    if isinstance(value, dict) and not _TRANSPORT_FIELDS.isdisjoint(value):
        return {key: part for key, part in value.items() if key not in _TRANSPORT_FIELDS}
    return value


def _model_observation(text: str | None) -> Any:
    """The same response may be mirrored in a JSON tool message."""
    if text and text.lstrip().startswith("{"):
        try:
            return _read_observation(json.loads(text))
        except (ValueError, RecursionError):
            pass
    return text


def tool_attempt_fingerprint(name: str, arguments: dict[str, Any], schema: dict[str, Any]) -> str:
    """Compare attempts under the offered defaults without modifying the invocation."""
    required = schema.get("required", ())
    defaults = {
        key: field["default"]
        for key, field in schema.get("properties", {}).items()
        if isinstance(field, dict) and "default" in field and key not in required
    }
    return stable_hash([name, {**defaults, **arguments}])


def failure_prerequisite(result: ToolCallResult) -> str | None:
    """The only renewable write rejection is a proven, pre-publication read requirement."""
    if (result.tool_name in {"file_edit", "file_write"} and result.error_code == "FILE_READ_REQUIRED"
            and result.effect_state is ToolEffectState.FAILED_NO_EFFECT):
        return result.file_read_scope
    return None


def observe_read(blocks: dict[str, str | None], result: ToolCallResult) -> None:
    """Allow re-admission after a recorded read. The tool still verifies the live revision."""
    if (result.tool_name != "file_read" or not result.success or not result.file_read_scope
            or not isinstance(result.data, dict) or not result.data.get("version")):
        return
    for fingerprint, scope in tuple(blocks.items()):
        if scope == result.file_read_scope:
            del blocks[fingerprint]


def can_revisit_read(result: ToolCallResult) -> bool:
    """Only explicit, replayable reads can recover at the same target."""
    metadata = result.effect_metadata
    details = result.data if isinstance(result.data, dict) else {}
    return (
        not result.success
        and str(result.error_code or "").strip().upper() in _REVISITABLE
        and metadata is not None
        and metadata.effect_class is ToolEffectClass.READ_ONLY
        and metadata.replay_policy is ToolEffectReplayPolicy.READ_ONLY
        and details.get("retryable") is not False
        and details.get("terminal") is not True
    )


@dataclass(frozen=True, slots=True)
class BatchProgress:
    """Counts refer to one complete batch, including duplicates within it."""

    observations: int
    novel: int
    unchanged: int
    waiting: bool
    response: ProgressResponse


@dataclass(slots=True)
class ToolProgress:
    """Track target/result pairs since the last instruction or successful effect."""

    revision: int = 0
    unchanged: int = 0
    response: ProgressResponse = "continue"
    _seen: set[str] = field(default_factory=set, repr=False)

    def observe(self, results: Iterable[tuple[str, ToolCallResult]], *, revision: int) -> BatchProgress:
        """Observe a whole model decision once, regardless of its parallel fan-out."""
        if revision != self.revision:
            self.revision = revision
            self._reset()

        observed = novel = 0
        waiting = False
        pollable = True
        for target, result in results:
            observed += 1
            metadata = result.effect_metadata
            if result.success and (metadata is None or metadata.effect_class is not ToolEffectClass.READ_ONLY):
                self._reset()
                novel += 1
                continue
            data = result.data
            details = data if isinstance(data, dict) else {}
            replayable = (
                result.success and metadata is not None
                and metadata.replay_policy is ToolEffectReplayPolicy.READ_ONLY
                and details.get("terminal") is not True and details.get("retryable") is not False
            )
            pollable &= replayable
            waiting |= replayable and str(details.get("status", "")).strip().lower() in _PENDING_STATES
            # A fresh call ID, duration or error description cannot establish progress.
            if result.success:
                observation = stable_hash([target, "read", _read_observation(data), _model_observation(result.model_text)])
            elif can_revisit_read(result):
                # Ruling out a different candidate is useful even if every lookup missed.
                waiting |= str(result.error_code or "").upper() in _TRANSIENT
                observation = stable_hash([target, "failure", result.error_code])
            else:
                # Changing rejected arguments does not establish a new observation.
                observation = stable_hash([result.tool_name, "blocked", result.error_code])
            if observation not in self._seen:
                self._seen.add(observation)
                novel += 1
        if observed:
            self.unchanged = 0 if novel else self.unchanged + 1
            if novel:
                self.response = "continue"
            elif self.response in ("redirect", "finalize"):
                self.response = "finalize"
            elif waiting and pollable:
                # Independent read-only checks can accompany an in-flight operation.
                self.response = "poll" if self.unchanged % _POLL_NOTICE_INTERVAL == 0 else "continue"
            elif self.unchanged >= (_TRANSIENT_REPEATS if waiting else _STATIC_REPEATS):
                self.response = "redirect"
        return BatchProgress(observed, novel, self.unchanged, waiting, self.response)

    def _reset(self) -> None:
        self.unchanged = 0
        self.response = "continue"
        self._seen.clear()

    def snapshot(self) -> ToolProgress:
        """Give each checkpoint and resumed attempt independent state."""
        return replace(self, _seen=self._seen.copy())

    def to_dict(self) -> dict[str, Any]:
        return {
            "revision": self.revision, "unchanged": self.unchanged,
            "seen": sorted(self._seen), "response": self.response,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ToolProgress:
        response = value["response"]
        if response not in ("continue", "poll", "redirect", "finalize"):
            raise ValueError("Invalid tool progress response")
        return cls(
            revision=int(value["revision"]), unchanged=int(value["unchanged"]),
            _seen=set(value["seen"]), response=response,
        )

"""Data contracts for the permission gateway.

All enums are string-valued so they survive JSON round-trips across
IPC / API boundaries without a custom encoder.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from time import time
from typing import Any

from magi.core.tool_scope import binds_approval_to_tool

__all__ = [
    "EMPTY_PERMISSION_EVIDENCE",
    "PermissionDecision",
    "PermissionEvidence",
    "PermissionOutcome",
    "PermissionRequest",
    "PermissionRule",
    "PermissionScope",
    "RiskLevel",
    "ToolOrigin",
]


# RiskLevel is promoted to the SDK layer so plugin tools can depend on it
# without importing host internals. This re-export preserves identity:
#   from magi.control.permission.contracts import RiskLevel
#   from magi_plugin_sdk.permissions import RiskLevel
# both resolve to the SAME object.
from magi_plugin_sdk.permissions import RiskLevel  # noqa: F401 (re-export)


@dataclass(frozen=True, slots=True)
class PermissionEvidence:
    """Host observations at the final argument boundary. They never grant permission."""

    memory_basis: str | None = field(default=None, repr=False)
    unverified_destination: bool = False


EMPTY_PERMISSION_EVIDENCE = PermissionEvidence()


class PermissionScope(str, Enum):
    """Scope attached to a user-created permission rule."""

    ONE_SHOT = "one_shot"
    SESSION = "session"
    PERSISTENT_EXACT = "persistent_exact"
    PERSISTENT_PATTERN = "persistent_pattern"


class PermissionOutcome(str, Enum):
    """Terminal result of a permission decision."""

    ALLOWED = "allowed"
    DENIED = "denied"
    KILL_LISTED = "kill_listed"
    TIMED_OUT = "timed_out"


class ToolOrigin(str, Enum):
    """Which subsystem initiated the tool call.

    Used by the gateway to tag decisions and, later, to decide whether
    the caller is allowed to promote rules (e.g. subagent calls cannot
    create persistent rules on behalf of the user).
    """

    CHAT = "chat"
    SUBAGENT = "subagent"
    SKILL = "skill"
    BACKGROUND = "background"
    SCHEDULED = "scheduled"
    UNKNOWN = "unknown"


@dataclass(slots=True)
class PermissionRequest:
    """A single ``(tool, args)`` invocation awaiting a gate decision."""

    request_id: str
    tool_name: str
    arguments: dict[str, Any]
    risk_level: RiskLevel
    origin: ToolOrigin
    agent_id: str
    session_id: str | None
    turn_id: str | None
    workspace: str | None
    #: Short human-facing preview (first N chars of command, diff summary…).
    preview: str | None = None
    #: Classifier signals that drove the risk tier (``["fs_write", "outside_workspace"]``).
    signals: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time)
    timeout_seconds: float | None = None
    expires_at: float | None = None
    #: 6-char human-typeable correlation token derived deterministically
    #: from ``request_id``. Surfaced in the channel slash-command UX so
    #: a WeChat / Telegram user can type ``/approve <short_id>`` instead
    #: of the full 32-char request_id. Scoped per-session for lookup
    #: (cross-session collisions are tolerated — same session has at
    #: most a handful of pending requests, so the 24-bit space is
    #: collision-resistant in practice). Defaults to the last 6 hex
    #: chars of ``request_id``.
    short_id: str = ""
    # Show the basis only on the private confirmation surface, never in channel fanout.
    memory_basis: str | None = field(default=None, repr=False)

    @staticmethod
    def requires_single_approval(tool_name: str, risk_level: RiskLevel, arguments: dict[str, Any]) -> bool:
        """A previous decision cannot establish a new target or recipient."""
        return (
            risk_level is RiskLevel.DESTRUCTIVE or binds_approval_to_tool(tool_name, arguments)
            or (tool_name == "agent" and "handoff" in arguments)
        )

    @property
    def allow_once_only(self) -> bool:
        return self.memory_basis is not None or self.requires_single_approval(self.tool_name, self.risk_level, self.arguments)

    def __post_init__(self) -> None:
        if not self.short_id and self.request_id:
            # Derive short_id from request_id deterministically so the
            # two are always paired. Last 6 chars rather than first 6
            # — uuid4 hex has uniform entropy throughout, but using
            # the tail keeps the "ULID-ish prefix carries timestamp"
            # invariant if request_id semantics ever change to ULID.
            self.short_id = self.request_id[-6:].lower()

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    @staticmethod
    def derive_short_id(request_id: str) -> str:
        """Compute the short_id that ``__post_init__`` would assign to
        a request with the given request_id. Exposed for callers that
        need to mention the short_id before the PermissionRequest
        instance exists (rare; mostly tests + slash-command parser
        helpers)."""
        return request_id[-6:].lower()

    def to_dict(self) -> dict[str, Any]:
        created_at_ms = int(self.created_at * 1000)
        expires_at_ms = int(self.expires_at * 1000) if self.expires_at else None
        return {
            "request_id": self.request_id,
            "short_id": self.short_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "risk_level": self.risk_level.value,
            "allow_once_only": self.allow_once_only,
            "origin": self.origin.value,
            "agent_id": self.agent_id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "workspace": self.workspace,
            "preview": "\n".join(filter(None, (self.preview, self.memory_basis))) or None,
            "signals": list(self.signals),
            "created_at": self.created_at,
            "created_at_ms": created_at_ms,
            "timeout_seconds": self.timeout_seconds,
            "expires_at": self.expires_at,
            "expires_at_ms": expires_at_ms,
        }


@dataclass(slots=True)
class PermissionDecision:
    """Outcome of evaluating a :class:`PermissionRequest`."""

    request_id: str
    outcome: PermissionOutcome
    #: ``"auto"``, ``"user"``, ``"rule:<rule_id>"``, ``"kill_list:<key>"``, ``"timeout"``
    source: str
    #: Optional human-readable rationale shown in the trace UI.
    reason: str | None = None
    #: If the user chose a persistent scope during the prompt, this is
    #: the rule that was (or should be) written.
    recorded_rule: "PermissionRule | None" = None
    decided_at: float = field(default_factory=time)

    @property
    def allowed(self) -> bool:
        return self.outcome is PermissionOutcome.ALLOWED

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "outcome": self.outcome.value,
            "source": self.source,
            "reason": self.reason,
            "recorded_rule": (
                self.recorded_rule.to_dict() if self.recorded_rule else None
            ),
            "decided_at": self.decided_at,
        }


@dataclass(slots=True)
class PermissionRule:
    """A user-authored rule that short-circuits future gate decisions.

    Matching semantics:

    * ``PERSISTENT_EXACT`` / ``SESSION`` — match iff ``tool_name`` plus
      the full ``arguments`` dict equals ``matcher``.
    * ``PERSISTENT_PATTERN`` — match iff ``tool_name`` matches and each
      key in ``matcher`` is present in the request args with a string
      value that matches the pattern glob / prefix.
    * ``ONE_SHOT`` rules are never stored; they exist only as a
      terminal value on a single decision.
    """

    rule_id: str
    tool_name: str
    scope: PermissionScope
    matcher: dict[str, Any]
    allow: bool
    created_at: float = field(default_factory=time)
    note: str | None = None

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "tool_name": self.tool_name,
            "scope": self.scope.value,
            "matcher": self.matcher,
            "allow": self.allow,
            "created_at": self.created_at,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "PermissionRule":
        return cls(
            rule_id=payload["rule_id"],
            tool_name=payload["tool_name"],
            scope=PermissionScope(payload["scope"]),
            matcher=dict(payload.get("matcher", {})),
            allow=bool(payload.get("allow", True)),
            created_at=float(payload.get("created_at", time())),
            note=payload.get("note"),
        )

"""Wire-safe identities and contracts for the plugin execution boundary.

The host issues connection, invocation and resource identities. Plugins declare
capabilities and return data; they never choose the authority of an invocation.
"""

from __future__ import annotations

import math
from enum import Enum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

from .versioning import PLUGIN_PROTOCOL_VERSION, PluginVersion

SDK_VERSION = "0.2.11"
RuntimeIdentifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]*$")]


class RuntimeModel(BaseModel):
    """Reject unknown wire fields instead of silently dropping requested behavior."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ConnectionStatus(str, Enum):
    DISABLED = "disabled"
    SETUP_REQUIRED = "setup_required"
    AUTH_REQUIRED = "auth_required"
    READY = "ready"
    DEGRADED = "degraded"
    FAILED = "failed"


class PluginConnection(RuntimeModel):
    """An independently configured binding, distinct from its installed package."""

    connection_id: RuntimeIdentifier
    plugin_id: RuntimeIdentifier
    display_name: str = Field(min_length=1, max_length=256)
    enabled: bool = False
    settings: dict[str, JsonValue] = Field(default_factory=dict)
    credential_refs: dict[str, str] = Field(default_factory=dict)
    revision: int = Field(default=0, ge=0)


class CapabilityGrant(RuntimeModel):
    """Host-issued permission scoped to a connection and bounded resources."""

    grant_id: RuntimeIdentifier
    connection_id: RuntimeIdentifier
    capability: str = Field(min_length=1, max_length=128)
    scopes: list[str] = Field(default_factory=list, max_length=128)
    expires_at: float | None = None

    @field_validator("expires_at")
    @classmethod
    def finite_expiry(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Grant expiration must be finite")
        return value


InvocationTrigger = Literal["user", "model", "schedule", "ingress", "system"]


class InvocationIdentity(RuntimeModel):
    """Trusted caller identity attached by the host, never by plugin arguments."""

    invocation_id: RuntimeIdentifier
    plugin_id: RuntimeIdentifier
    connection_id: RuntimeIdentifier
    principal_id: RuntimeIdentifier
    task_id: str | None = None
    session_id: str | None = None
    trigger: InvocationTrigger
    accepted_at_ms: int | None = Field(default=None, gt=0)


class ResourceRef(RuntimeModel):
    """Opaque, revocable reference to host-managed content."""

    resource_id: RuntimeIdentifier
    connection_id: RuntimeIdentifier
    media_type: str = Field(min_length=1, max_length=256)
    size_bytes: int = Field(ge=0)
    version: str = Field(min_length=1, max_length=256)
    display_name: str = Field(default="", max_length=512)


class SourceChange(RuntimeModel):
    """A source object's revision; deletion describes source state, not forgetting."""

    object_id: str = Field(min_length=1, max_length=1024)
    version: str = Field(min_length=1, max_length=256)
    operation: Literal["upsert", "delete"] = "upsert"
    occurred_at: float | None = None
    payload: dict[str, JsonValue] = Field(default_factory=dict)
    resources: list[ResourceRef] = Field(default_factory=list)

    @field_validator("occurred_at")
    @classmethod
    def finite_timestamp(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Source timestamp must be finite")
        return value


class SourceCoverageScope(RuntimeModel):
    """Exact content selection covered by a source observation, independent of identity."""

    query: str = Field(default="", max_length=4096)
    start: float | None = Field(default=None, allow_inf_nan=False)
    end: float | None = Field(default=None, allow_inf_nan=False)
    object_ids: list[str] = Field(default_factory=list, max_length=1000)
    containers: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def ordered_range(self) -> SourceCoverageScope:
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("Coverage start must precede its exclusive end")
        return self


class SourceCoverage(RuntimeModel):
    """Provider evidence about scope, fields and observation time; never inferred from a cursor."""

    scope: SourceCoverageScope = Field(default_factory=SourceCoverageScope)
    fields: list[str] = Field(default_factory=lambda: ["content"], max_length=100)
    checked_at: float = Field(ge=0, allow_inf_nan=False)
    snapshot_as_of: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    completeness: Literal["complete", "partial", "unknown"] = "unknown"
    consistency: Literal["snapshot", "best_effort"] = "best_effort"
    gaps: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def consistent_claim(self) -> SourceCoverage:
        if self.completeness == "complete" and self.gaps:
            raise ValueError("Complete coverage cannot contain gaps")
        if self.consistency == "snapshot" and self.snapshot_as_of is None:
            raise ValueError("Snapshot coverage requires an observation boundary")
        if self.snapshot_as_of is not None and self.snapshot_as_of > self.checked_at:
            raise ValueError("Snapshot cannot follow its check time")
        return self


class SourceChangeBatch(RuntimeModel):
    """Changes and an opaque progress token acknowledged together by the host."""

    changes: list[SourceChange] = Field(default_factory=list, max_length=10000)
    next_cursor: str | None = Field(default=None, max_length=65536)
    complete: bool = True
    watermark_ts: float | None = None
    stats: dict[str, JsonValue] = Field(default_factory=dict)
    coverage: SourceCoverage | None = None

    @model_validator(mode="after")
    def coverage_requires_terminal_page(self) -> SourceChangeBatch:
        if not self.complete and self.coverage is not None and self.coverage.completeness == "complete":
            raise ValueError("An unfinished sync cannot claim complete coverage")
        return self

    @field_validator("watermark_ts")
    @classmethod
    def finite_watermark(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Source watermark must be finite")
        return value


class CapabilityReadiness(RuntimeModel):
    """One authoritative capability state shared by UI and execution admission."""

    capability_id: RuntimeIdentifier
    connection_id: RuntimeIdentifier
    status: ConnectionStatus
    reason_code: str | None = None
    message: str | None = None


class OperationSpec(RuntimeModel):
    """Business operation independent of the interface that invokes it."""

    operation_id: RuntimeIdentifier
    description: str = Field(min_length=1, max_length=4096)
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue]
    triggers: list[InvocationTrigger] = Field(min_length=1)
    required_capabilities: list[str] = Field(default_factory=list)
    effect: Literal["read_only", "local_write", "external_write", "destructive"]
    replay: Literal["read_only", "idempotent", "idempotent_with_key", "non_idempotent", "reconcilable"]
    idempotency_key_parameter: str | None = Field(default=None, min_length=1, max_length=128)
    timeout_seconds: float = Field(default=30, gt=0, le=3600)
    max_request_age_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_replay_contract(self) -> OperationSpec:
        if self.replay == "idempotent_with_key":
            if not self.idempotency_key_parameter:
                raise ValueError("Idempotent operations must declare a key parameter")
            properties = self.input_schema.get("properties", {})
            required = self.input_schema.get("required", [])
            if self.idempotency_key_parameter not in properties or self.idempotency_key_parameter not in required:
                raise ValueError("Idempotency key must be a required input property")
        elif self.idempotency_key_parameter is not None:
            raise ValueError("Idempotency key requires idempotent_with_key replay")
        if (self.effect == "read_only") != (self.replay == "read_only"):
            raise ValueError("Read-only effect and replay declarations must agree")
        return self


class OperationResult(RuntimeModel):
    """Durable outcome; timeout/cancellation cannot imply that no effect occurred."""

    status: Literal["succeeded", "failed", "cancelled", "uncertain"]
    value: JsonValue = None
    model_text: str | None = Field(
        default=None,
        description="Optional model observation; never used to determine operation status or validate value.",
    )
    resources: list[ResourceRef] = Field(default_factory=list)
    error_code: str | None = None
    message: str | None = None


class PluginHandshake(RuntimeModel):
    """Peer versions that the worker must compare with its actual runtime."""

    protocol_version: Literal[2]
    sdk_version: PluginVersion
    plugin_id: RuntimeIdentifier
    connection_id: RuntimeIdentifier


__all__ = [
    "PLUGIN_PROTOCOL_VERSION",
    "SDK_VERSION",
    "CapabilityGrant",
    "CapabilityReadiness",
    "ConnectionStatus",
    "InvocationIdentity",
    "InvocationTrigger",
    "OperationResult",
    "OperationSpec",
    "PluginConnection",
    "PluginHandshake",
    "ResourceRef",
    "RuntimeIdentifier",
    "RuntimeModel",
    "SourceChange",
    "SourceChangeBatch",
]

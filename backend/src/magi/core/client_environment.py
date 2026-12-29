"""Advisory client facts captured for one turn, never an authorization identity."""

from __future__ import annotations

from typing import Literal


from pydantic import BaseModel, ConfigDict, Field, field_validator

from magi_plugin_sdk.timezones import validate_timezone_id

CLIENT_ENVIRONMENT_MAX_AGE_SECONDS = 30 * 60


class ClientEnvironment(BaseModel):
    """Minimal client-reported context; raw user agents and device IDs stay out."""

    model_config = ConfigDict(extra="forbid", strict=True)

    timezone: str | None = Field(default=None, min_length=1, max_length=128)
    os: Literal["macos", "windows", "linux", "ios", "android", "unknown"] = "unknown"

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        return validate_timezone_id(value)

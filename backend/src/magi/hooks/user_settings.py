"""Explicit host shell hooks, owned by the Magi service configuration."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
import json
import logging
from pathlib import Path

from magi_plugin_sdk.hooks import HookEventType
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..config.loader import get_config_dir
from .registry import HookRegistry
from .shell_handler import build_shell_hook_handler

logger = logging.getLogger(__name__)


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)

    command: str = Field(min_length=1)
    matcher: str | None = Field(default=None, min_length=1)
    timeout_s: float | None = Field(default=None, gt=0)


def _iter_hook_specs(path: Path) -> Iterator[tuple[HookEventType, _Command]]:
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, UnicodeError, ValueError):
        logger.warning("Cannot read shell hook configuration at %s", path)
        return
    if not isinstance(settings, dict):
        logger.warning("Shell hook configuration must be an event map")
        return
    for name, entries in settings.items():
        try:
            event = HookEventType(name)
        except ValueError:
            logger.warning("Unsupported shell hook event %.80r", name)
            continue
        if not isinstance(entries, list):
            logger.warning("Expected a list of commands for %s", event.value)
            continue
        for index, value in enumerate(entries):
            try:
                yield event, _Command.model_validate(value)
            except ValidationError:
                logger.warning("Invalid command configuration for %s at index %d", event.value, index)


async def load_user_hook_handlers(registry: HookRegistry) -> int:
    """Install explicit local commands. Invalid entries do not affect other registrations."""
    path = get_config_dir() / "hooks.json"
    specs = await asyncio.to_thread(lambda: list(_iter_hook_specs(path)))
    for event, spec in specs:
        source = f"hooks.json:{event.value}"
        handler = build_shell_hook_handler(command=spec.command, timeout_s=spec.timeout_s, source=source)
        registry.register(event, handler, matcher=spec.matcher, source=source)
    if specs:
        logger.info("Loaded %d user hook handlers from %s", len(specs), path)
    return len(specs)

"""Run an explicit service hook using the SDK input and decision contracts."""

from __future__ import annotations

from dataclasses import replace
import logging

from magi_plugin_sdk.hooks import HookContext, HookDecision, HookHandler
from magi_plugin_sdk.subprocess import run_bounded_subprocess
from pydantic import TypeAdapter, ValidationError

logger = logging.getLogger(__name__)

DEFAULT_SHELL_TIMEOUT_S = 60.0
_CONTEXT = TypeAdapter(HookContext)
_DECISION = TypeAdapter(HookDecision)


def build_shell_hook_handler(
    *,
    command: str,
    timeout_s: float | None = None,
    source: str | None = None,
) -> HookHandler:
    """Receive one JSON context on stdin and accept at most one complete decision."""
    timeout = DEFAULT_SHELL_TIMEOUT_S if timeout_s is None else timeout_s

    async def handler(ctx: HookContext) -> HookDecision:
        try:
            result = await run_bounded_subprocess(
                command,
                shell=True,
                input_bytes=_CONTEXT.dump_json(ctx) + b"\n",
                max_spill_bytes=0,
                timeout=timeout,
                label="magi.hook",
            )
        except (OSError, ValueError) as exc:
            logger.warning("Cannot run shell hook source=%s error_type=%s", source, type(exc).__name__)
            return HookDecision.cont(source=source)

        if result.timed_out:
            logger.warning("Shell hook timed out source=%s timeout=%.1fs", source, timeout)
        elif result.returncode == 2:
            reason = result.stderr.tail.decode("utf-8", errors="replace").strip()
            return HookDecision.deny(reason or "Denied by hook", source=source)
        elif result.returncode != 0:
            logger.warning(
                "Shell hook failed code=%s source=%s stderr_bytes=%d",
                result.returncode, source, result.stderr.total_bytes,
            )
        elif result.stdout.truncated:
            logger.warning("Discarding incomplete hook decision source=%s", source)
        elif result.stdout.tail.strip():
            try:
                decision = _DECISION.validate_json(result.stdout.tail)
            except ValidationError:
                logger.warning("Invalid shell hook decision source=%s", source)
            else:
                return replace(decision, source=source)
        return HookDecision.cont(source=source)

    return handler

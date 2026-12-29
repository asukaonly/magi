"""Adapt the SDK external-agent stream to the host delegation runtime."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass
from pathlib import Path

from magi_plugin_sdk.providers import ExternalAgentEvent, ExternalAgentProvider, ExternalAgentRequest

from magi_plugin_sdk.runtime import InvocationIdentity

from .base import AdapterRunOutcome, CancelToken, OnEvent, wait_for_run_or_cancel
from ..contracts import CostInfo, DelegateRequest, RunEvent


@dataclass(frozen=True, slots=True)
class PluginExternalAgentAdapter:
    """A single provider, its host-minted recipient and a revocation check."""

    provider: ExternalAgentProvider
    identity: InvocationIdentity
    current: Callable[[], bool]

    async def run(
        self,
        req: DelegateRequest,
        *,
        cwd: Path,
        stdout_path: Path,
        stderr_path: Path,
        on_event: OnEvent,
        cancel_token: CancelToken,
        binary_path: str,
    ) -> AdapterRunOutcome:
        if not self.current() or self.identity.task_id != req.delegation_id or self.identity.session_id != req.session_id:
            raise PermissionError("External agent provider connection was revoked")
        request = ExternalAgentRequest(
            identity=self.identity,
            prompt=req.prompt,
            workspace=str(cwd),
            files_hint=req.files_hint,
            constraints=req.constraints.model_dump(mode="json"),
            timeout_seconds=req.timeout_s,
            model=req.model,
        )

        async def consume() -> AdapterRunOutcome:
            completed = None
            count = 0
            async with aclosing(self.provider.stream(request)) as stream:
                async for raw in stream:
                    count += 1
                    if not self.current() or count > 100000:
                        raise RuntimeError(
                            "External agent provider revoked or stream limit exceeded"
                        )
                    event = ExternalAgentEvent.model_validate(raw)
                    if completed is not None:
                        raise ValueError("External agent emitted after completion")
                    if event.kind == "completed":
                        if event.result is None:
                            raise ValueError(
                                "External agent completion requires a result"
                            )
                        completed = event.result
                    else:
                        await on_event(
                            RunEvent(
                                kind=event.kind,
                                ts_ms=int(time.time() * 1000),
                                payload=dict(event.payload),
                            )
                        )
                if not self.current():
                    raise PermissionError("External agent provider connection was revoked")
                if completed is None:
                    raise ValueError("External agent stream ended without a result")
                return AdapterRunOutcome(
                    exit_code=(
                        completed.exit_code
                        if completed.status == "succeeded"
                        else (completed.exit_code or 1)
                    ),
                    summary=completed.summary,
                    error=completed.error
                    or (None if completed.status == "succeeded" else completed.status),
                    cancelled=completed.status == "cancelled",
                    cost=CostInfo(
                        usd=completed.cost_usd,
                        input_tokens=completed.usage.input_tokens,
                        output_tokens=completed.usage.output_tokens,
                    ),
                )

        async def terminate() -> None:
            # Cancelling the consumer closes the bounded worker stream in finally.
            return None

        outcome, cancelled = await asyncio.wait_for(
            wait_for_run_or_cancel(
                consume(), cancel_token=cancel_token, terminate=terminate
            ),
            req.timeout_s,
        )
        return outcome or AdapterRunOutcome(
            exit_code=1, summary=None, cost=None, error="cancelled", cancelled=cancelled
        )

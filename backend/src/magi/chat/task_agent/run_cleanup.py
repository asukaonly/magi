"""Terminate foreground work through the owners bound at runtime assembly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.control.session_store import ControlSessionStore
from magi.core.logger import get_logger

logger = get_logger(__name__)


class ChildRunCancellation(Protocol):
    async def cancel_run_workers(
        self, *, session_id: str, run_id: str, run_revision: int, reason: str, include_transferred: bool,
    ) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class SessionRunCleanup:
    plans: ControlSessionStore
    children: ChildRunCancellation | None

    async def cancel(self, run: AgentRun, *, strict: bool) -> list[str]:
        """Revoke owned work. Privacy changes must also reach transferred children."""
        child_ids: list[str] = []
        failures: list[Exception] = []
        if self.children is not None:
            try:
                child_ids = await self.children.cancel_run_workers(
                    session_id=run.session_id, run_id=run.run_id, run_revision=run.revision,
                    reason="session_run_cancelled", include_transferred=strict,
                )
            except Exception as exc:
                logger.warning("Failed to cancel child runs", session_id=run.session_id, run_id=run.run_id, exc_info=True)
                failures.append(exc)
        try:
            await self.plans.cancel_run_plan(run.session_id, run_id=run.run_id)
        except Exception as exc:
            logger.warning("Failed to cancel run plan", session_id=run.session_id, run_id=run.run_id, exc_info=True)
            failures.append(exc)
        if failures and strict:
            raise RuntimeError("Failed to revoke all owned run state") from failures[0]
        return child_ids

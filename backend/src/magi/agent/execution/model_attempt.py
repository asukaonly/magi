"""Privacy-safe attribution of individual provider attempts to one decision."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator
from uuid import uuid4

from magi.runtime_trace.context_sent import InputPrivacy
from magi.runtime_trace.run_events import AgentRunEventType
from magi.control.run_control import CancellationRaised, RetractRaised
from magi.llm.output_limit import OutputLimitReached
from magi.llm.provider_bridge.models import ProviderUsage
from magi.llm.provider_bridge.tool_protocol import UnexpectedToolCallError

from .journal import AgentRunJournal
from .task_budget import task_budget_snapshot


def attach_usage(fields: dict[str, Any], usage: ProviderUsage | None) -> None:
    """Only known, normalized provider counts enter the journal."""
    if usage is not None:
        fields.update(
            usage_available=True, input_tokens=usage.prompt_tokens,
            output_tokens=usage.completion_tokens, reasoning_tokens=usage.reasoning_tokens,
        )


@dataclass(frozen=True, slots=True)
class ModelDecision:
    """One logical request, including all of its generation retries."""

    journal: AgentRunJournal | None
    step_index: int
    instruction_version: int
    reason: str
    decision_id: str = field(default_factory=lambda: uuid4().hex)
    input_privacy: InputPrivacy | None = None

    @asynccontextmanager
    async def attempt(
        self, *, request_id: str, number: int, retry_reason: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Capture what was charged at dispatch even if the provider never returned usage."""
        fields = {
            **task_budget_snapshot(),
            "branch_id": self.journal.run_id if self.journal else None,
            "instruction_version": self.instruction_version,
            "decision_id": self.decision_id,
            "step_index": self.step_index,
            "call_reason": self.reason,
            "attempt": number,
            "retry_reason": retry_reason,
            "request_id": request_id,
            "usage_available": False,
        }
        status = "interrupted"
        try:
            yield fields
            status = "returned"
        except RetractRaised:
            status = "retracted"
            raise
        except UnexpectedToolCallError as exc:
            status = "failed"
            attach_usage(fields, exc.usage)
            raise
        except OutputLimitReached as exc:
            status = "output_limit"
            if exc.usage is not None:
                fields.update(
                    usage_available=True, input_tokens=exc.token_count("prompt_tokens"),
                    output_tokens=exc.token_count("completion_tokens"),
                    reasoning_tokens=exc.token_count("reasoning_tokens"),
                )
            raise
        except (asyncio.CancelledError, CancellationRaised):
            status = "cancelled"
            raise
        except Exception:
            status = "failed"
            raise
        finally:
            if self.journal is not None:
                await self.journal.append(
                    AgentRunEventType.MODEL_ATTEMPT,
                    step_index=self.step_index,
                    payload={**fields, "status": status},
                )

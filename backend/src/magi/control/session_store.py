"""Per-session state for the agent control plane.

Holds the non-permission state shared across the control-plane tools:

* **Plan mode** — whether the session is currently in read-only
  planning, which tools are allowed while in that mode, and the
  authoring plan text.
* **Run plan** — the durable, versioned plan maintained by ``todo_write``.
* **Ask state** — the last outstanding ``ask_user_question`` request
  for the session, so the UI can render or replay it even if the IPC
  event was missed.

Plan mode is process-local. Questions and run plans are persisted in the runtime
database; orphaned questions are cancelled at startup.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Literal

import aiosqlite
from pydantic import TypeAdapter, ValidationError

from magi.core.operation_barrier import AsyncOperationBarrier
from magi.core.tool_context import PlanTargetBinder
from magi.core.sqlite import sqlite_connection_async

from .ask_contracts import AskState
from .ask_repository import AskRepository
from .ask_delivery import AskDeliveryIntent, AskDeliveryRepository
from .persistence.asks import SqliteAskRepository
from .persistence.ask_deliveries import SqliteAskDeliveryRepository

from .run_plan import (
    PlanStatus,
    RunPlan,
    RunPlanError,
    RunPlanVersionConflict,
    TodoItem,
    TodoStatus,
    apply_plan_mutation,
)

__all__ = [
    "AskState",
    "ControlSessionClearedError",
    "ControlSessionStore",
    "PlanModeState",
    "RunPlan",
    "RunPlanError",
    "RunPlanVersionConflict",
    "TodoItem",
    "TodoStatus",
]


class ControlSessionClearedError(RuntimeError):
    """Raised when a control-state operation crosses a full data clear."""


@dataclass(slots=True)
class PlanModeState:
    active: bool = False
    #: Tools that are allowed while plan mode is active. Empty or
    #: ``None`` means: fall back to the store-level default allowlist.
    allowed_tools: tuple[str, ...] = ()
    plan_text: str | None = None
    entered_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "allowed_tools": list(self.allowed_tools),
            "plan_text": self.plan_text,
            "entered_at": self.entered_at,
        }


_RUN_PLAN = TypeAdapter(RunPlan)


@dataclass(slots=True)
class _SessionEntry:
    plan: PlanModeState = field(default_factory=PlanModeState)
    run_plans: dict[str, RunPlan | aiosqlite.Row] = field(default_factory=dict)
    ask: AskState | None = None

    def plan_for(self, run_id: str) -> RunPlan | None:
        """Decode only the requested run. Invalid state cannot become an absent plan."""
        row = self.run_plans.get(run_id)
        if row is None or isinstance(row, RunPlan):
            return row
        try:
            plan = _RUN_PLAN.validate_json(row["plan_json"], strict=True)
        except ValidationError:
            raise RunPlanError("Stored run plan does not meet the execution contract") from None
        if (plan.session_id, plan.run_id, plan.plan_id, plan.version, plan.required, plan.status.value) != (
            row["session_id"], row["run_id"], row["plan_id"], row["version"], row["required"], row["status"],
        ):
            raise RunPlanError("Stored run plan does not match its index")
        self.run_plans[run_id] = plan
        return plan


DEFAULT_PLAN_MODE_ALLOWED_TOOLS: tuple[str, ...] = (
    # Planning controls remain callable independently of their state effects.
    "enter_plan_mode",
    "exit_plan_mode",
    "todo_write",
    "ask_user_question",
    "request_reasoning_depth",
)


class ControlSessionStore:
    """Process-wide control state plus durable, versioned run plans."""

    def __init__(
        self,
        *,
        db_path: str | Path | None = None,
        ask_repository: AskRepository | None = None,
        default_plan_mode_allowed_tools: Iterable[str] = DEFAULT_PLAN_MODE_ALLOWED_TOOLS,
    ) -> None:
        self._db_path = str(Path(db_path).expanduser()) if db_path is not None else None
        self._ask_repository = ask_repository or (SqliteAskRepository(self._db_path) if self._db_path else None)
        self._ask_delivery_repository = SqliteAskDeliveryRepository(self._db_path) if self._db_path else None
        self._ask_delivery_planner: Callable[[str, str, tuple[str, ...]], Awaitable[AskDeliveryIntent | None]] | None = None
        self._entries: dict[str, _SessionEntry] = {}
        self._lock = asyncio.Lock()
        self._clear_barrier = AsyncOperationBarrier()
        self._clear_generation = 0
        self._clear_request_count = 0
        self._default_plan_mode_allowed_tools: tuple[str, ...] = tuple(
            default_plan_mode_allowed_tools
        )
        self._initialized = False

    async def initialize(self) -> None:
        """Index persisted plans by canonical run and recover pending questions."""
        if self._initialized:
            return
        if self._db_path is not None:
            async with sqlite_connection_async(self._db_path, profile="hot_write") as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT session_id, run_id, plan_id, version, required, status, plan_json FROM run_plans"
                ) as rows:
                    async for row in rows:
                        entry = self._entries.setdefault(row["session_id"], _SessionEntry())
                        entry.run_plans[row["run_id"]] = row
        if self._ask_repository is not None:
            for session_id, ask in await self._ask_repository.recover(now=time.time()):
                self._entries.setdefault(session_id, _SessionEntry()).ask = ask
        self._initialized = True

    async def shutdown(self) -> None:
        self._initialized = False

    @asynccontextmanager
    async def user_content_operation(
        self,
        *,
        expected_generation: int | None = None,
    ) -> AsyncIterator[int]:
        """Guard one logical control-state write against a full data clear.

        Callers that mutate state and then publish an event can wrap both steps
        in this boundary. This makes the mutation and its projection one clear
        operation instead of leaving a publish window after the store write.
        """
        generation = (
            self._clear_generation if expected_generation is None else int(expected_generation)
        )
        if self._clear_request_count > 0:
            raise ControlSessionClearedError("control session content is being cleared")
        async with self._clear_barrier.operation():
            if self._clear_request_count > 0 or generation != self._clear_generation:
                raise ControlSessionClearedError(
                    "control session operation crossed a full data clear"
                )
            yield generation

    @asynccontextmanager
    async def user_content_clear_boundary(self) -> AsyncIterator[None]:
        """Clear session content and reject writes until the global clear ends."""
        self._clear_request_count += 1
        self._clear_generation += 1
        try:
            async with self._clear_barrier.exclusive():
                async with self._lock:
                    await self._delete_all_run_plans()
                    if self._ask_repository is not None:
                        await self._ask_repository.clear()
                    self._entries.clear()
                yield
        finally:
            self._clear_request_count -= 1

    def user_content_generation(self) -> int:
        """Return the generation a new logical control operation must retain."""
        return self._clear_generation

    # ------------------------------------------------------------------
    # Plan mode
    # ------------------------------------------------------------------

    async def enter_plan_mode(
        self,
        session_id: str,
        *,
        allowed_tools: Iterable[str] | None = None,
    ) -> PlanModeState:
        async with self.user_content_operation():
            async with self._lock:
                entry = self._entries.setdefault(session_id, _SessionEntry())
                entry.plan = PlanModeState(
                    active=True,
                    allowed_tools=tuple(allowed_tools) if allowed_tools else (),
                    entered_at=time.time(),
                    plan_text=None,
                )
                return entry.plan

    async def exit_plan_mode(
        self,
        session_id: str,
        *,
        plan_text: str | None = None,
    ) -> PlanModeState:
        async with self.user_content_operation():
            async with self._lock:
                entry = self._entries.setdefault(session_id, _SessionEntry())
                entry.plan = PlanModeState(
                    active=False,
                    allowed_tools=(),
                    plan_text=plan_text,
                    entered_at=entry.plan.entered_at,
                )
                return entry.plan

    def plan_state(self, session_id: str | None) -> PlanModeState:
        if self._clear_request_count > 0 or session_id is None:
            return PlanModeState()
        entry = self._entries.get(session_id)
        return entry.plan if entry else PlanModeState()

    def plan_allows(self, session_id: str | None, tool_name: str, tool_effect_class: str) -> bool:
        """Allow declared read operations and planning controls in plan mode.

        If plan mode is off, every tool is allowed. If plan mode is on,
        other tools need a read-only effect resolved from their final arguments.
        """
        if self._clear_request_count > 0:
            return False
        state = self.plan_state(session_id)
        if not state.active:
            return True
        allowlist: tuple[str, ...] = state.allowed_tools or self._default_plan_mode_allowed_tools
        return tool_effect_class == "read_only" or tool_name in allowlist

    # ------------------------------------------------------------------
    # Run plan
    # ------------------------------------------------------------------

    async def mutate_run_plan(
        self,
        session_id: str,
        *,
        run_id: str,
        plan_id: str | None,
        expected_version: int,
        required: bool | None = None,
        status: str | None = None,
        item_mutations: Iterable[dict[str, Any]] = (),
        bind_target: PlanTargetBinder | None = None,
    ) -> RunPlan:
        """Apply one optimistic, versioned plan mutation."""
        normalized_session_id = str(session_id or "").strip()
        normalized_run_id = str(run_id or "").strip()
        if not normalized_session_id or not normalized_run_id:
            raise RunPlanError("session_id and run_id are required")
        async with self.user_content_operation():
            async with self._lock:
                entry = self._entries.setdefault(normalized_session_id, _SessionEntry())
                current = entry.plan_for(normalized_run_id)
                plan = apply_plan_mutation(
                    current,
                    session_id=normalized_session_id,
                    run_id=normalized_run_id,
                    plan_id=plan_id,
                    expected_version=expected_version,
                    required=required,
                    status=status,
                    item_mutations=item_mutations,
                )
                previous = {item.id: item for item in current.items} if current else {}
                settled = []
                for item in plan.items:
                    if item.status is TodoStatus.COMPLETED and (
                        plan.status is PlanStatus.COMPLETED or previous.get(item.id) != item
                    ):
                        target = bind_target(item.proof, item.target, item.evidence_refs) if bind_target else None
                        if target is None:
                            raise RunPlanError(
                                f"Missing current {item.proof} evidence for {item.id}. "
                                "Use the matching evidence_ref and target. Text needs no ID."
                            )
                        item = replace(item, target=target)
                    settled.append(item)
                plan = replace(plan, items=tuple(settled))
                await self._persist_run_plan(plan)
                entry.run_plans[normalized_run_id] = plan
                return plan

    async def cancel_run_plan(self, session_id: str, *, run_id: str) -> None:
        """Close the latest plan of this exact run under the mutation lock."""
        if not session_id.strip() or not run_id.strip():
            raise RunPlanError("session_id and run_id are required")
        async with self.user_content_operation(), self._lock:
            entry = self._entries.get(session_id)
            if entry is None:
                return
            current = entry.plan_for(run_id)
            if current is None or current.status.terminal:
                return
            plan = apply_plan_mutation(
                current, session_id=session_id, run_id=run_id, plan_id=current.plan_id,
                expected_version=current.version, required=None, status="cancelled", item_mutations=(),
            )
            await self._persist_run_plan(plan)
            entry.run_plans[run_id] = plan

    def current_run_plan(self, session_id: str, *, run_id: str) -> RunPlan | None:
        if self._clear_request_count > 0:
            return None
        entry = self._entries.get(session_id)
        return entry.plan_for(run_id) if entry is not None else None

    async def _persist_run_plan(self, plan: RunPlan) -> None:
        if self._db_path is None:
            return
        payload = _RUN_PLAN.dump_json(plan).decode()
        async with sqlite_connection_async(self._db_path, profile="hot_write") as db:
            await db.execute(
                """
                INSERT INTO run_plans (
                    plan_id, run_id, session_id, version, required, status,
                    plan_json, created_at_ms, updated_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_id) DO UPDATE SET
                    version = excluded.version,
                    required = excluded.required,
                    status = excluded.status,
                    plan_json = excluded.plan_json,
                    updated_at_ms = excluded.updated_at_ms
                """,
                (
                    plan.plan_id,
                    plan.run_id,
                    plan.session_id,
                    plan.version,
                    1 if plan.required else 0,
                    plan.status.value,
                    payload,
                    plan.created_at_ms,
                    plan.updated_at_ms,
                ),
            )
            await db.commit()

    async def _delete_all_run_plans(self) -> None:
        if self._db_path is None:
            return
        async with sqlite_connection_async(self._db_path, profile="hot_write") as db:
            await db.execute("DELETE FROM run_plans")
            await db.commit()

    async def clear_session(self, session_id: str) -> None:
        """Remove all control state and durable plans for one session."""
        normalized_session_id = str(session_id or "").strip()
        if not normalized_session_id:
            return
        async with self.user_content_operation():
            async with self._lock:
                if self._db_path is not None:
                    async with sqlite_connection_async(
                        self._db_path,
                        profile="hot_write",
                    ) as db:
                        await db.execute(
                            "DELETE FROM run_plans WHERE session_id = ?",
                            (normalized_session_id,),
                        )
                        await db.commit()
                if self._ask_repository is not None:
                    await self._ask_repository.clear(session_id=normalized_session_id)
                self._entries.pop(normalized_session_id, None)

    # ------------------------------------------------------------------
    # Ask state
    # ------------------------------------------------------------------

    @property
    def ask_delivery_repository(self) -> AskDeliveryRepository | None:
        return self._ask_delivery_repository

    def bind_ask_delivery_planner(self, planner: Callable[[str, str, tuple[str, ...]], Awaitable[AskDeliveryIntent | None]]) -> None:
        self._ask_delivery_planner = planner

    async def open_ask(
        self,
        session_id: str,
        *,
        question: str,
        options: Iterable[str] = (),
        allow_free_text: bool = True,
        timeout_seconds: float | None = None,
        request_id: str | None = None,
        deadline: float | None = None,
    ) -> AskState:
        async with self.user_content_operation() as generation:
            options = tuple(options)
            delivery = await self._ask_delivery_planner(session_id, question, options) if self._ask_delivery_planner else None
            now = time.time()
            timeout_value = float(timeout_seconds) if timeout_seconds is not None else None
            expires_at = deadline if deadline is not None else (now + timeout_value if timeout_value is not None else None)
            async with self._lock:
                entry = self._entries.setdefault(session_id, _SessionEntry())
                ask = AskState(
                    request_id=request_id or uuid.uuid4().hex,
                    question=question,
                    options=tuple(options),
                    allow_free_text=bool(allow_free_text),
                    asked_at=now,
                    timeout_seconds=timeout_value,
                    expires_at=expires_at,
                    clear_generation=generation,
                )
                if self._ask_repository is not None:
                    await self._ask_repository.open(session_id=session_id, ask=ask, delivery=delivery)
                entry.ask = ask
                return ask

    async def accept_ask_answer(self, request_id: str, answer: Any) -> bool:
        """Commit the first valid answer before waking any process-local waiter."""
        if not isinstance(answer, str) or not answer.strip():
            return False
        answer = answer.strip()
        async with self.user_content_operation():
            async with self._lock:
                entry = next((entry for entry in self._entries.values()
                              if entry.ask is not None and entry.ask.request_id == request_id), None)
                if entry is None or entry.ask is None:
                    return False
                ask = entry.ask
                now = time.time()
                if ask.status != "pending" or (ask.expires_at is not None and ask.expires_at <= now):
                    return False
                if not ask.allow_free_text and answer not in ask.options:
                    return False
                if self._ask_repository is not None:
                    settled = await self._ask_repository.resolve(request_id=request_id, answer=answer, now=now)
                    if settled is None:
                        return False
                ask.answer, ask.resolution, ask.answered_at = answer, "user", now
                return True

    async def close_ask(
        self,
        session_id: str,
        *,
        request_id: str,
        expected_generation: int,
        answer: str | None,
        resolution: str,
    ) -> AskState | None:
        async with self.user_content_operation(expected_generation=expected_generation):
            async with self._lock:
                entry = self._entries.get(session_id)
                if (
                    entry is None
                    or entry.ask is None
                    or entry.ask.request_id != request_id
                    or entry.ask.clear_generation != expected_generation
                ):
                    return None
                if entry.ask.status != "pending":
                    return entry.ask if entry.ask.resolution == resolution and entry.ask.answer == answer else None
                if self._ask_repository is not None:
                    closed = await self._ask_repository.close(
                        request_id=request_id, answer=answer, resolution=resolution, now=time.time(),
                    )
                    if closed is None:
                        return None
                entry.ask.answer = answer
                entry.ask.resolution = resolution
                entry.ask.answered_at = time.time()
                return entry.ask

    async def confirm_answer(self, session_id: str, request_id: str, answer: str) -> tuple[Literal["confirmed", "absent", "concluded"], bool]:
        """Read exact question arbitration, including answers to older questions."""
        async with self.user_content_operation():
            async with self._lock:
                if self._ask_repository is not None:
                    ask = await self._ask_repository.get(session_id=session_id, request_id=request_id)
                else:
                    ask = self.ask_state(session_id)
                    if ask is not None and ask.request_id != request_id:
                        ask = None
                if ask is None:
                    return "concluded", False
                if ask.status == "answered":
                    return ("confirmed" if ask.answer == answer.strip() else "concluded"), False
                if ask.status != "pending" or (ask.expires_at is not None and ask.expires_at <= time.time()):
                    return "concluded", False
                return "absent", True

    def ask_state(self, session_id: str) -> AskState | None:
        if self._clear_request_count > 0:
            return None
        entry = self._entries.get(session_id)
        return entry.ask if entry else None

    # ------------------------------------------------------------------
    # Test helpers
    # ------------------------------------------------------------------

    def reset(self, session_id: str | None = None) -> None:
        if session_id is None:
            self._entries.clear()
        else:
            self._entries.pop(session_id, None)

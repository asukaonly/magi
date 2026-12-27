"""Quiet condition checks with explicit scope, evidence and bounded model usage."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import AsyncContextManager, Protocol

from pydantic import BaseModel, ConfigDict

from ..core.logger import get_logger
from .models import TaskNotFoundError
from .service import PersonalTaskService
from .watch_batch import WatchInputFits, WatchScan, prepare_watch_batch
from .watch_models import (
    AttentionWatch,
    WatchDecision,
    WatchMutation,
    WatchMutationResult,
    WatchPage,
)
from .watch_store import watch_from_row

logger = get_logger(__name__)


WatchDispatchCheck = Callable[[], Awaitable[None]]


class _WatchInvalidated(Exception):
    """The watch or its evidence changed while waiting for model capacity."""


class WatchMemoryBoundary(Protocol):
    def memory_operation_epoch(self) -> int: ...
    def memory_operation_guard(self) -> AsyncContextManager[None]: ...


class WatchEvidencePort(Protocol):
    memory: WatchMemoryBoundary

    def digest(self, event: dict) -> str: ...
    async def current(self, user_id: str, identities: list[str]) -> list[dict]: ...
    async def governance_revision(self) -> str: ...
    async def watch_sources(
        self, user_id: str, selected: list[str] | None = None, *, events: Sequence[dict] = (),
    ) -> dict[str, str]: ...
    async def watch_position(self) -> int: ...
    async def watch_pending(self, user_id: str, sources: list[str], *, after: int) -> bool: ...
    async def watch_changes(
        self, user_id: str, sources: list[str], *, started_at: float, after: int,
    ) -> WatchScan: ...


class WatchVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    condition_met: bool
    supported: bool


class AttentionWatchService:
    def __init__(
        self,
        tasks: PersonalTaskService,
        evidence: WatchEvidencePort,
        generate: Callable[[str, bool, WatchDispatchCheck], Awaitable[str]],
        fits: WatchInputFits,
    ) -> None:
        self.tasks = tasks
        self.evidence = evidence
        self.generate = generate
        self.fits = fits
        self._tick_lock = asyncio.Lock()

    async def mutate(
        self, user_id: str, command: WatchMutation, *, offered_sources: dict[str, str] | None = None,
    ) -> WatchMutationResult:
        generation = self.tasks._generation
        if self.tasks._clearing:
            raise RuntimeError("Attention watch writes are paused for data clearing")
        bindings = {}
        if command.fields:
            sources = await self.evidence.watch_sources(user_id, command.fields.sources)
            if offered_sources is not None and any(
                offered_sources.get(name) != version for name, version in sources.items()
            ):
                raise ValueError("Choose unchanged sources shown in this turn's watch list")
            bindings = {key: value for key, value in sources.items() if value}
            if set(command.fields.sources) != sources.keys():
                raise ValueError(
                    "Choose sources with authorized saved material before creating a watch"
                )
        start_after = None
        if command.action in {"create", "update", "resume"}:
            start_after = await self.evidence.watch_position()
        if generation != self.tasks._generation:
            raise RuntimeError("Attention watch operation crossed a data clear")
        result = await self.tasks.mutate_watch(
            user_id, command, start_after=start_after, source_bindings=bindings,
        )
        if result.watch:
            try:
                result.watch = await self.get(user_id, result.watch.id)
            except TaskNotFoundError:
                result.watch = None
        return result

    async def _sources_current(self, row: dict, names: list[str], events: Sequence[dict] = ()) -> bool:
        current = await self.evidence.watch_sources(row["user_id"], names, events=events)
        return current.keys() == set(names) and {
            key: value for key, value in current.items() if value
        } == json.loads(row["source_bindings_json"])

    async def validate_result(self, row: dict) -> AttentionWatch:
        """Reopen a stored result under the caller's task and memory guards."""
        if row["result_json"]:
            expected = json.loads(row["evidence_json"])
            events = await self.evidence.current(row["user_id"], list(expected))
            current = {event["event_id"]: self.evidence.digest(event) for event in events}
            if (
                current != expected
                or not await self._sources_current(row, watch_from_row(row).sources, events)
                or row["governance_revision"] != await self.evidence.governance_revision()
            ):
                await self.tasks.store.invalidate_watch_result(row)
                row = dict(row, result_json=None, check_status="invalidated")
        return watch_from_row(row)

    async def page(
        self, user_id: str, offset: int = 0, *, offered_sources: dict[str, str] | None = None,
    ) -> WatchPage:
        async with self.tasks.lock, self.evidence.memory.memory_operation_guard():
            await self.tasks.store.expire_watches(user_id)
            rows = await self.tasks.store.watch_rows(user_id, offset=offset)
            sources = await self.evidence.watch_sources(user_id)
            if offered_sources is not None:
                for name, version in sources.items():
                    if offered_sources.setdefault(name, version) != version:
                        raise ValueError("The connected source changed during this turn")
            return WatchPage(
                items=[await self.validate_result(row) for row in rows[:50]],
                sources=list(sources),
                next_offset=offset + 50 if len(rows) > 50 else None,
            )

    async def get(self, user_id: str, identity: str) -> AttentionWatch:
        async with self.tasks.lock, self.evidence.memory.memory_operation_guard():
            await self.tasks.store.expire_watches(user_id)
            return await self.validate_result(await self.tasks.store.watch_row(user_id, identity))

    async def verify_result(self, user_id: str, identity: str, version: int, *, for_review: bool = False) -> None:
        """A prepared result is immutable for one matched watch version."""
        try:
            watch = await self.get(user_id, identity)
        except TaskNotFoundError as exc:
            raise RuntimeError("The watch is no longer available") from exc
        if watch.version != version or watch.result is None:
            raise RuntimeError("The watch evidence is no longer available")
        if for_review and not await self.may_surface(user_id, watch, now=time.time()):
            raise RuntimeError("The watch is no longer current for review")

    async def may_surface(self, user_id: str, watch: AttentionWatch, *, now: float) -> bool:
        """A delayed notice or review requires an open task and a current deadline."""
        if watch.expires_at is not None and now >= watch.expires_at:
            return False
        return not watch.item_id or await self.tasks.store.watch_parent_open(user_id, watch.item_id)

    async def tick(self, user_id: str) -> None:
        if self._tick_lock.locked() or self.tasks._clearing:
            return
        async with self._tick_lock:
            await self.tasks.store.expire_watches(user_id)
            for row in await self.tasks.store.active_watch_rows(user_id):
                if row["last_attempt_at"] is not None and time.time() - row["last_attempt_at"] < 3600:
                    continue
                try:
                    await self.evaluate(row)
                except Exception:
                    logger.warning(
                        "Attention watch check failed", watch_id=row["id"], exc_info=True
                    )

    async def _held_originals(self, row: dict, revision: str) -> list[dict]:
        """Re-open provisional citations, retaining neither a draft notice nor its wording."""
        expected = json.loads(row["evidence_json"])
        if not expected:
            return []
        events = await self.evidence.current(row["user_id"], list(expected))
        if (row["governance_revision"] != revision
                or {event["event_id"]: self.evidence.digest(event) for event in events} != expected):
            await self.tasks.store.invalidate_watch_result(row)
            return []
        return events

    async def evaluate(self, row: dict) -> None:
        memory = self.evidence.memory
        epoch = memory.memory_operation_epoch()
        async with self.tasks.lock, memory.memory_operation_guard():
            if self.tasks._clearing:
                return
            await self.tasks.store.expire_watches(row["user_id"])
            current = await self.tasks.store.watch_row(row["user_id"], row["id"])
            if current["version"] != row["version"] or current["status"] != "active":
                return
            row = current
            if row["last_attempt_at"] is not None and time.time() - row["last_attempt_at"] < 3600:
                return
            watch = watch_from_row(row)
            try:
                if not await self._sources_current(row, watch.sources):
                    await self.tasks.store.interrupt_watch_check(row, "source_unavailable")
                    return
                revision = await self.evidence.governance_revision()
                held = await self._held_originals(row, revision)
                scan = await self.evidence.watch_changes(
                    row["user_id"], watch.sources, started_at=row["updated_at"], after=row["scan_after"],
                )
                batch = prepare_watch_batch(watch.condition, held, scan, self.fits)
                if batch and batch.events and not await self._sources_current(row, watch.sources, batch.events):
                    await self.tasks.store.interrupt_watch_check(row, "source_unavailable")
                    return
            except Exception:
                await self.tasks.store.interrupt_watch_check(row, "failed")
                raise
            if batch is None:
                await self.tasks.store.interrupt_watch_check(row, "needs_review")
                return
            events = batch.events
            if not events:
                await self.tasks.store.finish_watch_check(
                    row, after=batch.after, has_backlog=batch.has_backlog, result=None,
                    evidence={event["event_id"]: self.evidence.digest(event) for event in held}, governance=revision,
                )
                return
            claimed_at = await self.tasks.store.reserve_watch_check(row)
            if claimed_at is None:
                return
            row = dict(row, last_attempt_at=claimed_at)
            snapshot = {event["event_id"]: self.evidence.digest(event) for event in events}

        async def still_current() -> bool:
            """The caller holds both task and memory guards."""
            if epoch != memory.memory_operation_epoch() or self.tasks._clearing:
                return False
            await self.tasks.store.expire_watches(row["user_id"])
            current = await self.tasks.store.watch_row(row["user_id"], row["id"])
            if current["version"] != row["version"] or current["status"] != "active":
                return False
            if current["scan_after"] != row["scan_after"] or current["last_attempt_at"] != claimed_at:
                return False
            originals = await self.evidence.current(row["user_id"], list(snapshot))
            if not await self._sources_current(row, watch.sources, originals):
                await self.tasks.store.interrupt_watch_check(row, "source_unavailable")
                return False
            current_evidence = {event["event_id"]: self.evidence.digest(event) for event in originals}
            if (
                current_evidence != snapshot
                or revision != await self.evidence.governance_revision()
            ):
                await self.tasks.store.interrupt_watch_check(row, "invalidated")
                return False
            return True

        async def before_dispatch() -> None:
            async with self.tasks.lock, memory.memory_operation_guard():
                if not await still_current():
                    raise _WatchInvalidated

        prompt = batch.prompt
        try:
            decision = WatchDecision.model_validate_json(
                await asyncio.wait_for(self.generate(prompt, False, before_dispatch), 90)
            )
            by_id = {event["event_id"]: event for event in events}
            if any(
                c.event_id not in by_id or c.quote not in by_id[c.event_id]["content"]
                for c in decision.citations
            ):
                raise ValueError("Watch result contains unsupported citations")
            if decision.matched and not batch.has_backlog:
                async with self.tasks.lock, memory.memory_operation_guard():
                    if not await still_current():
                        return
                review = WatchVerification.model_validate_json(
                    await asyncio.wait_for(
                        self.generate(
                            json.dumps(
                                {
                                    "input": json.loads(prompt),
                                    "proposed_result": decision.model_dump(),
                                },
                                ensure_ascii=False,
                            ),
                            True,
                            before_dispatch,
                        ),
                        60,
                    )
                )
                if not review.condition_met or not review.supported:
                    raise ValueError("Watch result did not pass evidence review")
            async with self.tasks.lock, memory.memory_operation_guard():
                if not await still_current():
                    return
                pending = batch.has_backlog or (
                    decision.matched and await self.evidence.watch_pending(row["user_id"], watch.sources, after=batch.after)
                )
                await self.tasks.store.finish_watch_check(
                    row, after=batch.after, has_backlog=pending,
                    result=decision.model_dump_json() if decision.matched and not pending else None,
                    evidence={c.event_id: snapshot[c.event_id] for c in decision.citations},
                    governance=revision,
                )
        except (TaskNotFoundError, _WatchInvalidated):
            return
        except Exception:
            await self.tasks.store.interrupt_watch_check(row, "failed")
            raise


_service: AttentionWatchService | None = None


def bind_attention_watch_service(service: AttentionWatchService | None) -> None:
    global _service
    _service = service


def get_attention_watch_service() -> AttentionWatchService:
    if _service is None:
        raise RuntimeError("Attention watch service is unavailable")
    return _service

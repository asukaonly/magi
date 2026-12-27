"""Shared concurrency limiter for LLM requests."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
from contextvars import Context, ContextVar
from dataclasses import dataclass, field
from enum import IntEnum
from typing import AsyncIterator, Awaitable, Callable, Iterator, TypeVar
from urllib.parse import urlparse

from ..core.logger import get_logger

T = TypeVar("T")
logger = get_logger(__name__)

# Give sequential foreground calls a chance to re-enter between local CPU steps.
_FOREGROUND_GRACE_SECONDS = 0.2
_MAX_BACKGROUND_BYPASSES = 8
_MAX_RESERVATION_SECONDS = 5.0
_MAX_ANTICIPATION_SECONDS = 10.0
_BACKGROUND_RECHECK_SECONDS = 0.2
_BACKGROUND_PROBE_IDLE_SECONDS = 5 * _BACKGROUND_RECHECK_SECONDS


class LLMRequestPriority(IntEnum):
    """Priority class for model-capacity scheduling."""

    HIGH = 0
    MEDIUM = 1
    LOW = 2

    @classmethod
    def coerce(cls, value: "LLMRequestPriority | str | int | None") -> "LLMRequestPriority":
        if value is None:
            return cls.HIGH
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"high", "foreground", "interactive"}:
                return cls.HIGH
            if normalized in {"medium", "normal", "manual"}:
                return cls.MEDIUM
            if normalized in {"low", "background", "maintenance"}:
                return cls.LOW
        return cls(int(value))


_MODEL_PRIORITY: ContextVar[LLMRequestPriority] = ContextVar(
    "model_priority", default=LLMRequestPriority.HIGH,
)


def effective_model_priority(priority: LLMRequestPriority | str | int | None = None) -> LLMRequestPriority:
    """Explicit provider options may further defer work but cannot raise its priority."""
    return max(_MODEL_PRIORITY.get(), LLMRequestPriority.coerce(priority))


@contextmanager
def model_priority_scope(priority: LLMRequestPriority) -> Iterator[None]:
    """Bind the capacity class for all nested calls in this task, including streams."""
    token = _MODEL_PRIORITY.set(effective_model_priority(priority))
    try:
        yield
    finally:
        _MODEL_PRIORITY.reset(token)


@dataclass(slots=True)
class LLMConcurrencyStats:
    """Runtime stats for one concurrency bucket."""

    limit: int
    active: int
    waiting: int


@dataclass(slots=True, eq=False)
class _Waiter:
    priority: LLMRequestPriority


@dataclass(slots=True)
class _LimiterState:
    limit: int
    active: int = 0
    waiters: list[_Waiter] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    active_by_priority: dict[LLMRequestPriority, int] = field(default_factory=dict)
    defer_background: bool = False
    foreground_until: float = 0
    background_bypasses: int = 0
    reservations: dict[ForegroundReservation, None] = field(default_factory=dict)
    last_probe: float = 0
    anticipation_until: float = 0

    def oldest_background(self) -> _Waiter | None:
        return next((w for w in self.waiters if w.priority != LLMRequestPriority.HIGH), None)

    def foreground_pending(self, now: float) -> bool:
        high = LLMRequestPriority.HIGH
        return bool(
            self.reservations
            or self.foreground_until > now
            or self.active_by_priority.get(high)
            or any(w.priority == high for w in self.waiters)
        )

    def notify_all(self) -> None:
        # All mutations run synchronously on the owning event loop, including
        # cancellation and timer callbacks. Each wait observes one generation.
        self.changed.set()
        self.changed = asyncio.Event()

    def note_background_demand(self, now: float) -> None:
        # Carry a continuous pre-claim delay into the permit queue. More tickets
        # cannot restart this clock while an actual waiter is present.
        if self.oldest_background() is None:
            if (
                now - self.last_probe > _BACKGROUND_PROBE_IDLE_SECONDS
                or not self.anticipation_until
            ):
                self.anticipation_until = now + _MAX_ANTICIPATION_SECONDS
            self.last_probe = now

    def consume_reservation(self) -> None:
        # Expiry callbacks may run later than admission on a busy loop.
        while self.reservations:
            ticket = next(iter(self.reservations))
            pending = ticket.active
            ticket.release()
            if pending:
                break


class ForegroundReservation:
    """One expiring opportunity to enter a constrained bucket. Holds no permit."""

    def __init__(self) -> None:
        self._state: _LimiterState | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._renewed = False

    @property
    def active(self) -> bool:
        return self._timer is not None and self._timer.when() > asyncio.get_running_loop().time()

    def release(self) -> None:
        """Withdraw this ticket only, even if a later request uses the same bucket."""
        if self._timer is not None and self._state is not None:
            self._timer.cancel()
            self._timer = None
            del self._state.reservations[self]
            self._state.notify_all()
            self._state = None

    def renew(self, *, ttl_seconds: float) -> bool:
        """Refresh a pending handoff once. An admitted or expired ticket stays closed."""
        if not self.active or self._renewed or not ttl_seconds > 0:
            return False
        self._renewed = True
        self._schedule_expiry(ttl_seconds)
        return True

    def _schedule_expiry(self, ttl_seconds: float) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().call_later(
            min(ttl_seconds, _MAX_RESERVATION_SECONDS), self.release, context=Context()
        )


class LLMConcurrencyLimiter:
    """Process-wide shared semaphore pool for LLM requests."""

    def __init__(
        self,
        *,
        default_limit: int = 1,
        high_priority_reserved_slots: int = 1,
    ) -> None:
        if default_limit < 1:
            raise ValueError("default_limit must be at least 1")
        if high_priority_reserved_slots < 0:
            raise ValueError("high_priority_reserved_slots must be non-negative")
        self._default_limit = int(default_limit)
        self._high_priority_reserved_slots = int(high_priority_reserved_slots)
        self._states: dict[str, _LimiterState] = {}

    @staticmethod
    def build_key(
        *,
        provider_name: str,
        model_name: str,
        request_family: str,
        base_url: str | None = None,
        provider_instance_id: str | None = None,
        provider_plan: str | None = None,
    ) -> str:
        provider = str(provider_name or "").strip().lower() or "unknown"
        provider_instance = str(provider_instance_id or "").strip().lower() or provider
        plan = str(provider_plan or "").strip().lower() or "api"
        model = str(model_name or "").strip().lower() or "unknown"
        family = str(request_family or "").strip().lower() or "chat"
        host = LLMConcurrencyLimiter._normalize_base_url_host(base_url) or provider
        return f"{provider}::{provider_instance}::{plan}::{host}::{model}::{family}"

    @staticmethod
    def _normalize_base_url_host(base_url: str | None) -> str | None:
        if not base_url:
            return None

        raw_value = str(base_url).strip()
        if not raw_value:
            return None

        parsed = urlparse(raw_value)
        if not parsed.netloc and parsed.path and "://" not in raw_value:
            parsed = urlparse(f"//{raw_value}")

        host = (parsed.netloc or parsed.hostname or "").strip().lower()
        if not host:
            return None
        return host

    def get_stats(self, key: str) -> LLMConcurrencyStats:
        state = self._states.get(key)
        if state is None:
            return LLMConcurrencyStats(limit=self._default_limit, active=0, waiting=0)
        return LLMConcurrencyStats(
            limit=state.limit, active=state.active, waiting=len(state.waiters)
        )

    def reserve_foreground(
        self,
        key: str,
        *,
        ttl_seconds: float,
        limit: int | None = None,
        defer_background: bool = False,
    ) -> ForegroundReservation:
        """Defer future background starts until an interactive request is admitted."""
        ticket = ForegroundReservation()
        if not ttl_seconds > 0 or not self._constrained(limit, defer_background):
            return ticket
        state = self._state_for(key, limit=limit)
        ticket._schedule_expiry(ttl_seconds)
        ticket._state = state
        state.reservations[ticket] = None
        return ticket

    def background_delay(
        self, key: str, *, limit: int | None = None, defer_background: bool = False
    ) -> float:
        """Suggest a short delay before claiming work. Zero always permits queueing."""
        state = self._states.get(key)
        if state is None or not self._constrained(limit, defer_background):
            return 0.0
        now = asyncio.get_running_loop().time()
        if not state.foreground_pending(now):
            return 0.0
        state.note_background_demand(now)
        return max(0.0, min(_BACKGROUND_RECHECK_SECONDS, state.anticipation_until - now))

    def has_foreground_pressure(self) -> bool:
        """Skip scenario/adapter resolution on idle background queue polls."""
        now = asyncio.get_running_loop().time()
        return any(
            state.reservations or (state.defer_background and state.foreground_pending(now))
            for state in self._states.values()
        )

    def _constrained(self, limit: int | None, defer_background: bool) -> bool:
        return defer_background or (self._default_limit if limit is None else limit) == 1

    async def run_with_limit(
        self,
        key: str,
        operation: Callable[[], Awaitable[T]],
        *,
        limit: int | None = None,
        priority: LLMRequestPriority | str | int | None = None,
        defer_background: bool = False,
    ) -> T:
        """Run an awaitable factory while holding one permit for the key."""
        async with self.limit(
            key, limit=limit, priority=priority, defer_background=defer_background
        ):
            return await operation()

    @asynccontextmanager
    async def limit(
        self,
        key: str,
        *,
        limit: int | None = None,
        priority: LLMRequestPriority | str | int | None = None,
        defer_background: bool = False,
    ) -> AsyncIterator[None]:
        """Hold one model-capacity permit for the duration of a block."""
        state = self._state_for(key, limit=limit)
        request_priority = LLMRequestPriority.coerce(priority)
        await self._acquire_slot(
            state, request_priority, limit=limit, defer_background=defer_background
        )
        try:
            yield
        finally:
            self._release_slot(state, request_priority)

    async def _acquire_slot(
        self,
        state: _LimiterState,
        request_priority: LLMRequestPriority,
        *,
        limit: int | None,
        defer_background: bool,
    ) -> None:
        waiter = _Waiter(request_priority)
        loop = asyncio.get_running_loop()
        arrived = loop.time()
        self._maybe_update_limit(state, limit)
        constrained = self._constrained(state.limit, defer_background)
        if state.defer_background != constrained:
            state.defer_background = constrained
            state.foreground_until = 0
            state.notify_all()
        if request_priority != LLMRequestPriority.HIGH:
            state.note_background_demand(arrived)
        state.waiters.append(waiter)
        waited = admitted = False
        try:
            while True:
                until = state.foreground_until
                if state.reservations:
                    until = max(until, state.anticipation_until)
                remaining = until - loop.time()
                if self._next_waiter(state, remaining) is waiter:
                    break
                waited = True
                timer = None
                if remaining > 0 and state.active == 0:
                    timer = loop.call_at(until, state.notify_all)
                try:
                    await state.changed.wait()
                finally:
                    if timer is not None:
                        timer.cancel()
            oldest = state.oldest_background()
            if oldest is None or oldest is waiter:
                state.background_bypasses = 0
            else:
                state.background_bypasses += 1
            if request_priority == LLMRequestPriority.HIGH:
                # A reservation is only a scheduling hint, never authorization.
                state.consume_reservation()
            else:
                state.anticipation_until = loop.time() + _MAX_ANTICIPATION_SECONDS
            state.active += 1
            self._increment(state.active_by_priority, request_priority)
            admitted = True
        finally:
            state.waiters.remove(waiter)
            state.notify_all()
            if waited:
                logger.info(
                    "Model capacity wait ended",
                    priority=request_priority.name,
                    queue_ms=round((loop.time() - arrived) * 1000),
                    admitted=admitted,
                    constrained=state.defer_background,
                )

    def _release_slot(
        self,
        state: _LimiterState,
        request_priority: LLMRequestPriority,
    ) -> None:
        state.active -= 1
        self._decrement(state.active_by_priority, request_priority)
        if state.defer_background and request_priority == LLMRequestPriority.HIGH:
            state.foreground_until = asyncio.get_running_loop().time() + _FOREGROUND_GRACE_SECONDS
        state.notify_all()

    def _next_waiter(self, state: _LimiterState, grace: float) -> _Waiter | None:
        """Preserve FIFO ties and grant one older background turn after sustained demand."""
        if state.active >= state.limit:
            return None
        high = LLMRequestPriority.HIGH
        foreground = next((w for w in state.waiters if w.priority == high), None)
        background_active = state.active - state.active_by_priority.get(high, 0)
        oldest = state.oldest_background()
        give_turn = oldest is not None and state.background_bypasses >= _MAX_BACKGROUND_BYPASSES
        if state.defer_background:
            # Keep the queue here, where cancellation and prioritization still work.
            # A single-slot endpoint cannot preempt an already admitted request.
            if background_active:
                return None
            if give_turn:
                return oldest if state.active == 0 else None
            if state.active or grace > 0:
                return foreground
        elif background_active >= max(1, state.limit - self._high_priority_reserved_slots):
            return foreground
        if give_turn:
            return oldest
        return foreground or min(state.waiters, key=lambda w: w.priority)

    @staticmethod
    def _increment(bucket: dict[LLMRequestPriority, int], priority: LLMRequestPriority) -> None:
        bucket[priority] = bucket.get(priority, 0) + 1

    @staticmethod
    def _decrement(bucket: dict[LLMRequestPriority, int], priority: LLMRequestPriority) -> None:
        next_count = bucket.get(priority, 0) - 1
        if next_count <= 0:
            bucket.pop(priority, None)
            return
        bucket[priority] = next_count

    def _state_for(self, key: str, *, limit: int | None = None) -> _LimiterState:
        effective_limit = int(limit) if limit is not None else self._default_limit
        if effective_limit < 1:
            raise ValueError("limit must be at least 1")

        state = self._states.get(key)
        if state is not None:
            return state

        state = _LimiterState(limit=effective_limit)
        self._states[key] = state
        return state

    def _maybe_update_limit(self, state: _LimiterState, new_limit: int | None) -> None:
        if new_limit is None:
            return

        effective_limit = int(new_limit)
        if effective_limit < 1:
            raise ValueError("limit must be at least 1")

        if effective_limit == state.limit:
            return

        state.limit = effective_limit
        state.notify_all()


_DEFAULT_LLM_CONCURRENCY_LIMITER: LLMConcurrencyLimiter | None = None


def get_llm_concurrency_limiter() -> LLMConcurrencyLimiter:
    """Return the process-wide shared concurrency limiter."""
    global _DEFAULT_LLM_CONCURRENCY_LIMITER
    if _DEFAULT_LLM_CONCURRENCY_LIMITER is None:
        _DEFAULT_LLM_CONCURRENCY_LIMITER = LLMConcurrencyLimiter()
    return _DEFAULT_LLM_CONCURRENCY_LIMITER

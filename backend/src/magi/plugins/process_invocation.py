"""Invocation-local state for supervised plugin process callbacks."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
import contextvars
from dataclasses import dataclass, field
from typing import Any

from magi_plugin_sdk.runtime import InvocationIdentity


@dataclass
class WorkerInvocation:
    future: Future[Any]
    identity: InvocationIdentity
    loop: asyncio.AbstractEventLoop | None
    deadline: float
    bootstrap: bool = False
    progress: Any = None
    tool_context: Any = None
    storage_handler: Any = None
    callback_context: contextvars.Context = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Only a hosted tool may delegate its caller's ambient authority.
        self.callback_context = contextvars.copy_context() if self.tool_context is not None else contextvars.Context()


@dataclass(eq=False)
class HostCallback:
    parent: str
    loop: asyncio.AbstractEventLoop
    result: Future[Any]
    settled: Future[None]
    task: asyncio.Task[Any] | None = None
    revoked: bool = False


@dataclass
class SourceLease:
    target: str
    source_type: str
    identity: InvocationIdentity
    loop: asyncio.AbstractEventLoop
    active: bool = True
    stopping: Future[None] | None = None

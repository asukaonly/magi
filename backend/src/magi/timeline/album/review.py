"""Run short-lived, cancellable period reads through owner and publication checks."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any, Literal

from ...memory.album_editions import album_revision
from ...memory.l2.experiences.curation import digest
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .editions import receipt, reopen, resume
from .material import Materials, MaterialScope
from .materials import read_materials
from .passages import local_passages, views
from .review_editor import ReviewEditor, project

Intent = Literal["read", "prepare", "select", "open", "resume"]


@dataclass(slots=True)
class _Run:
    owner: str
    task: asyncio.Task[dict[str, Any]]
    cancelled: bool = False


_ACTIVE: dict[str, _Run] = {}


def _owner(history: PersonalHistory) -> str:
    return digest([id(history.memory), history.user_id, history.client_id])


def evidence_key(materials: Materials) -> str:
    """Fingerprint every original, not only those named by a successful selection."""
    period = materials.scope.period
    return digest(
        [
            period.zone.key,
            period.start,
            period.end,
            period.rolling,
            sorted(materials.scope.read),
            sorted(materials.scope.share),
            [asdict(item) for item in materials.coverage],
            [
                [
                    row.event_id,
                    row.source,
                    row.timestamp,
                    row.revision,
                    row.model_allowed,
                    asdict(row.fact),
                ]
                for row in materials.originals
            ],
        ]
    )


async def _run(
    history: PersonalHistory, scope: MaterialScope, intent: Intent, token: str
) -> dict[str, Any]:
    memory = history.memory
    period = scope.period
    async with memory.memory_operation_guard():
        revision = await album_revision(memory)
        materials = await read_materials(history, scope)
        if revision != await album_revision(memory):
            raise HistoryChanged
        result: dict[str, Any] = {
            "start": period.start,
            "end": period.end,
            "coverage": materials.coverage,
            "passages": [],
            "offer": None,
            "blocked": None,
            "receipt": None,
        }
        if intent == "open":
            result["passages"] = views(await reopen(history, materials, token, revision))
            return result
        if intent == "resume":
            result["passages"] = views(resume(history, materials, token, revision))
            result["receipt"] = token
            return result
        if intent == "read":
            groups = local_passages(materials.originals, period.zone)
            result["passages"] = views(groups)
            result["receipt"] = receipt(history, revision, materials, groups)
            return result
        rows = materials.permitted
        incomplete = any(row.partial and row.family in scope.share for row in materials.coverage)
        if not rows or incomplete:
            if intent == "select":
                raise HistoryChanged
            result["blocked"] = "incomplete" if incomplete else "empty"
            return result
        payload = project(rows, period.zone)
        binding = digest(
            ["album-review", _owner(history), revision, evidence_key(materials), payload]
        )
        pool = getattr(memory, "scenario_llm_pool", None)
        editor = ReviewEditor(pool)
        if intent == "prepare":
            result["offer"], result["blocked"] = editor.prepare(binding, payload, len(rows))
            return result

    async def verify() -> None:
        async with memory.memory_operation_guard():
            if (
                memory.memory_clear_in_progress()
                or getattr(memory, "scenario_llm_pool", None) is not pool
                or revision != await album_revision(memory)
                or await read_materials(history, scope) != materials
                or getattr(memory, "scenario_llm_pool", None) is not pool
                or revision != await album_revision(memory)
            ):
                raise HistoryChanged

    # A slow provider must never block a deletion, seal or memory clear.
    groups = await editor.edit(
        binding=binding,
        token=token,
        rows=rows,
        zone=period.zone,
        payload=payload,
        check=verify,
    )
    result["passages"] = views(groups)
    result["receipt"] = receipt(history, revision, materials, groups)
    return result


async def review(
    history: PersonalHistory,
    scope: MaterialScope,
    intent: Intent,
    token: str | None,
) -> dict[str, Any]:
    if intent != "select":
        return await _run(history, scope, intent, token or "")
    if not token or token in _ACTIVE:
        raise HistoryChanged
    task = asyncio.create_task(_run(history, scope, intent, token))
    current = _ACTIVE[token] = _Run(_owner(history), task)
    try:
        result = await task
        if current.cancelled:
            raise HistoryChanged
        return result
    except asyncio.CancelledError as exc:
        if current.cancelled:
            raise HistoryChanged from exc
        raise
    finally:
        ReviewEditor.discard(token)
        _ACTIVE.pop(token, None)


def cancel(history: PersonalHistory, token: str) -> None:
    """Invalidate even a queued approval. A POST can outlive a disconnected gateway client."""
    current = _ACTIVE.get(token)
    if current:
        if current.owner == _owner(history):
            current.cancelled = True
            current.task.cancel()
    else:
        ReviewEditor.discard(token)

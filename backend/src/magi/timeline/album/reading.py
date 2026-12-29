"""Read a month locally, preview a model destination, or compare a confirmed selection."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Literal

from ...memory.history_governance import governance_revision
from ...memory.l2.experiences.curation import digest
from ...memory.l2.experiences.keeps import KeepStore
from ...memory.l2.experiences.reading_images import member_images
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .candidates import Month, Pool, build_pool
from .curator import Curator
from .selection import LIMIT, Pick, for_model, ranked

Intent = Literal["read", "prepare", "select", "compare"]


@dataclass(frozen=True)
class Scope:
    month: Month
    include_chat: bool
    imports_only: bool
    photos: bool


async def _collect(history: PersonalHistory, scope: Scope) -> Pool:
    keep_limit = 600
    kept = (
        []
        if scope.imports_only
        else await KeepStore(history.memory.memory_db_path, history.user_id).window(
            scope.month.start, scope.month.end, limit=keep_limit + 1
        )
    )
    pool = await build_pool(
        history,
        scope.month,
        saved=frozenset(kept[:keep_limit]),
        now=time.time(),
        include_chat=scope.include_chat,
        imports_only=scope.imports_only,
    )
    return Pool(pool.items, pool.partial or len(kept) > keep_limit, pool.sampled)


async def _views(history: PersonalHistory, picks: list[Pick], scope: Scope) -> list[dict[str, Any]]:
    images: dict[str, list[dict[str, Any]]] = {}
    if scope.photos and picks:
        originals = await history.originals([r.event_id for r in picks], include_archived=True)
        if len(originals) != len(picks):
            raise HistoryChanged
        images = await member_images(
            history.memory.memory_db_path, {row["event_id"]: row for row in originals}
        )
    return [
        {
            "event_id": p.event_id,
            "timestamp": p.timestamp,
            "source": p.source,
            "text": p.text,
            "kind": p.lane,
            "experience_id": p.experience_id,
            "photo": next(
                (pic for pic in images.get(p.event_id, []) if pic.get("connection_id")), None
            ),
        }
        for p in picks
    ]


def _inputs(pool: Pool, scope: Scope) -> list[Pick]:
    # An explicit keep affects local presentation only, never model eligibility.
    return for_model(
        [p for p in pool.items if scope.include_chat or p.source not in {"chat", "history_import"}]
    )


async def read_album(
    history: PersonalHistory,
    *,
    scope: Scope,
    intent: Intent,
    token: str | None,
) -> dict[str, Any]:
    """No model dispatch on open. Bind even unselected model inputs to the approval."""
    memory = history.memory
    async with memory.memory_operation_guard():
        revision = await governance_revision(memory)
        pool = await _collect(history, scope)
        if revision != await governance_revision(memory):
            raise HistoryChanged
        result: dict[str, Any] = {
            "items": [],
            "comparison": None,
            "offer": None,
            "partial": pool.partial,
            "start": scope.month.start,
            "end": scope.month.end,
        }
        if intent == "read":
            result["items"] = await _views(history, ranked(pool.items, limit=LIMIT), scope)
            if revision != await governance_revision(memory):
                raise HistoryChanged
            return result
        curator = Curator(getattr(memory, "scenario_llm_pool", None))
        choices = _inputs(pool, scope)
        binding = digest(
            [
                history.user_id,
                history.client_id,
                id(memory),
                str(scope),
                str(revision),
                [str(row) for row in choices],
            ]
        )
        if intent == "prepare":
            result["offer"] = curator.offer(binding, len(choices))
            return result

    async def verify() -> None:
        if memory.memory_clear_in_progress() or revision != await governance_revision(memory):
            raise HistoryChanged
        current = await _collect(history, scope)
        if _inputs(current, scope) != choices or revision != await governance_revision(memory):
            raise HistoryChanged

    async def before_send() -> None:
        async with memory.memory_operation_guard():
            await verify()

    # Do not hold the clear barrier while waiting for a provider slot or network.
    selected = await curator.select(
        binding=binding,
        token=token or "",
        choices=choices,
        check=before_send,
    )
    async with memory.memory_operation_guard():
        await verify()
        result["items"] = await _views(history, selected, scope)
        if intent == "compare":
            result["comparison"] = await _views(history, ranked(choices, limit=LIMIT), scope)
        if revision != await governance_revision(memory):
            raise HistoryChanged
        return result

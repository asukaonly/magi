"""Read a month locally, preview a model destination, or compare a confirmed selection."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import time
from typing import Any, Literal

from ...memory.history_governance import governance_revision
from ...memory.l2.experiences.curation import digest
from ...memory.l2.experiences.keeps import KeepStore
from ...memory.l2.experiences.reading_images import member_images
from ...memory.period_originals import ReviewPeriod
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .ballot import shortlist
from .candidates import Pool, build_pool
from .curator import Curator
from .imports import import_pool
from .selection import LIMIT, Pick, ranked

Intent = Literal["read", "prepare", "select", "compare"]


@dataclass(frozen=True)
class Scope:
    period: ReviewPeriod
    include_chat: bool
    import_job_id: str | None
    photos: tuple[tuple[str, str], ...]
    include_web: bool = False
    compare_history: bool = False


async def _collect(history: PersonalHistory, scope: Scope) -> Pool:
    if not scope.period.current(time.time()):
        raise HistoryChanged
    if scope.import_job_id:
        return await import_pool(history, scope.import_job_id, scope.period.zone, scope.period)
    keep_limit = 600
    kept = await KeepStore(history.memory.memory_db_path, history.user_id).window(
        scope.period.start, scope.period.end, limit=keep_limit + 1
    )
    pool = await build_pool(
        history,
        scope.period,
        saved=frozenset(kept[:keep_limit]),
        now=time.time(),
        include_chat=scope.include_chat,
        include_web=scope.include_web,
        compare_history=scope.compare_history,
    )
    return Pool(pool.items, pool.partial or len(kept) > keep_limit, pool.sampled)


async def _views(history: PersonalHistory, picks: list[Pick], scope: Scope) -> list[dict[str, Any]]:
    images: dict[str, list[dict[str, Any]]] = {}
    pictures = [p for p in picks if p.photo_connection]
    if pictures:
        originals = await history.originals([r.event_id for r in pictures], include_archived=True)
        if len(originals) != len(pictures):
            raise HistoryChanged
        images = await member_images(
            history.memory.memory_db_path, {row["event_id"]: row for row in originals}
        )
        for item in pictures:
            current = images.get(item.event_id, [])
            if (
                len(current) != 1
                or current[0].get("connection_id") != item.photo_connection
                or current[0]["source"] != item.source
                or (item.source, item.photo_connection or "") not in scope.photos
            ):
                raise HistoryChanged
    return [
        {
            "event_id": p.event_id,
            "timestamp": p.timestamp,
            "source": p.source,
            "text": p.text,
            "kind": p.lane,
            "experience_id": p.experience_id,
            "cue": {
                "kind": p.cue.kind,
                "baseline": p.cue.baseline,
                "count": p.cue.count,
                "days": p.cue.days,
                "distinct": p.cue.distinct,
                "link": asdict(p.cue.links[0]),
            }
            if p.cue
            else None,
            "photo": images[p.event_id][0] if p.photo_connection else None,
        }
        for p in picks
    ]


def _inputs(pool: Pool, scope: Scope) -> list[Pick]:
    # An explicit keep affects local presentation only, never model eligibility.
    return shortlist(
        [p for p in pool.items if scope.include_chat or p.source not in {"chat", "history_import"}],
        scope.period.zone,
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
            "photo_accounts": [
                {"source": source, "connection_id": connection}
                for source, connection in sorted(
                    {(p.source, p.photo_connection) for p in pool.items if p.photo_connection}
                )
            ],
            "items": [],
            "comparison": None,
            "offer": None,
            "partial": pool.partial,
            "start": scope.period.start,
            "end": scope.period.end,
        }
        if intent == "read":
            visible = [
                p
                for p in pool.items
                if not p.photo_connection or (p.source, p.photo_connection) in scope.photos
            ]
            result["items"] = await _views(history, ranked(visible, limit=LIMIT), scope)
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
            result["offer"] = curator.offer(binding, choices)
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
        zone=scope.period.zone,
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

"""Direct, reversible navigation between accepted chat turns using original L1 rows."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import aiosqlite

from ..core.sqlite import sqlite_connection_async
from ..events.events import EventTypes
from .archives.models import ArchivedL1Evidence
from .clear_generation import memory_clear_generation_on_connection
from .hybrid_retrieval.retained_scope import current_retained_scope
from .privacy_filter import should_exclude_event_from_llm
from .retained_governance import blocked_source_references, history_references, source_forget_ranges
from .sealed_originals import read_seals

Row = dict[str, Any]
Pair = tuple[Row, Row]
ExchangeVerifier = Callable[[str, tuple[Pair, ...]], Awaitable[bool]]
OriginalVerifier = Callable[[Row, str], Awaitable[bool]]
_RELATIONS = {"answers", "continues", "resumes"}
_ENDPOINTS = ("source_user", "source_assistant", "target_user", "target_assistant")
# Each branch can stop at the requested limit using its ordered endpoint index.
_NEIGHBORS = " UNION ALL ".join(
    f"SELECT * FROM chat_turn_links WHERE {column} = :anchor" for column in _ENDPOINTS
) + " ORDER BY source_seq DESC, target_seq DESC LIMIT :count"


@dataclass(frozen=True, slots=True)
class ChatTurnLink:
    """A later accepted turn refers to an earlier turn in the same conversation."""

    source_turn_id: str
    target_turn_id: str
    relation: str


def is_chat_original(row: Row, *, role: str) -> bool:
    metadata = row.get("metadata_json") or {}
    return bool(
        row.get("event_id") and row.get("source_item_id")
        and row["source_item_id"] == row.get("idempotency_key")
        and row.get("author_type") == role and row.get("content_type") == "text"
        and row.get("event_type") == (EventTypes.USER_MESSAGE if role == "user" else EventTypes.AI_RESPONSE)
        and isinstance(row.get("session_seq"), int)
        and isinstance(row.get("timestamp"), (int, float))
        and str(row.get("content") or "").strip()
        and row.get("deleted_at") is None
        and row.get("l1_retrieval_scope") in {"fact_authoritative", "conversation_only"}
        and row.get("correction_status", "uncorrected") == "uncorrected"
        and isinstance(metadata, dict) and not metadata.get("l2_batch_owner")
        and metadata.get("memory_owner_user_id", row["user_id"]) == row["user_id"]
    )


def _before(first: Row, second: Row) -> bool:
    return bool(
        first["session_seq"] < second["session_seq"] and first["timestamp"] <= second["timestamp"]
    )


def chat_turn_pairs(
    rows: Sequence[Row], *, user_id: str, session_id: str,
) -> dict[str, Pair]:
    """Select unambiguous live chat pairs. Callers also govern sources and model egress."""
    if not user_id or not session_id:
        return {}
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        if (
            row.get("source") == "chat" and row.get("turn_id")
            and row.get("user_id") == user_id and row.get("session_id") == session_id
        ):
            grouped[row["turn_id"]].append(row)
    pairs: dict[str, Pair] = {}
    for turn_id, members in grouped.items():
        if len(members) != 2:
            continue
        user, assistant = sorted(members, key=lambda item: item.get("author_type") != "user")
        if (
            is_chat_original(user, role="user") and is_chat_original(assistant, role="assistant")
            and user.get("memory_domain") == "user_authored"
            and user["event_id"] != assistant["event_id"]
            and user["source_item_id"] != assistant["source_item_id"]
            and _before(user, assistant)
        ):
            pairs[turn_id] = (user, assistant)
    return pairs


async def governed_chat_ids(db: aiosqlite.Connection, rows: Sequence[Row]) -> set[str]:
    """Check full lineage, including message replay identities and pending range barriers."""
    if not rows:
        return set()
    references = {row["event_id"]: history_references(row) for row in rows}
    blocked = await blocked_source_references(db, tuple(ref for refs in references.values() for ref in refs))
    if "*" in blocked:
        return set()
    ranges = await source_forget_ranges(db)
    seals = await read_seals(db)
    return {
        row["event_id"] for row in rows
        if seals.allows(row) and blocked.isdisjoint(references[row["event_id"]])
        and not any(start <= row["timestamp"] <= end for start, end in ranges)
    }


def _ordered(source: Pair, target: Pair) -> bool:
    return (
        _before(target[1], source[0])
        and len({row["source_item_id"] for row in (*source, *target)}) == 4
        and len({row["event_id"] for row in (*source, *target)}) == 4
    )


@dataclass(frozen=True, slots=True, repr=False)
class ActiveDialogue:
    """Chronological, complete L1 pairs. Chat must still attest the precise persona and transcript."""

    turns: tuple[Pair, ...]
    relations: tuple[str, ...]
    generation: int


_MAX_DIALOGUE_TURNS = 4


async def _linear_edges(db: aiosqlite.Connection, anchor: str) -> list[aiosqlite.Row] | None:
    """Read raw edges first. A hidden continuation must not turn into a standalone answer."""
    pending = [anchor]
    seen = {anchor}
    links: dict[tuple[str, str], aiosqlite.Row] = {}
    while pending:
        current = pending.pop()
        neighbors = list(await db.execute_fetchall(_NEIGHBORS, {"anchor": current, "count": 3}))
        if len(neighbors) > 2:
            return None
        for row in neighbors:
            key = row["source_user"], row["target_user"]
            if current not in key or row["relation"] not in _RELATIONS:
                return None
            links[key] = row
            for endpoint in key:
                if endpoint not in seen:
                    if len(seen) >= _MAX_DIALOGUE_TURNS:
                        return None
                    seen.add(endpoint)
                    pending.append(endpoint)
    ordered = sorted(links.values(), key=lambda link: link["source_seq"])
    if len(ordered) + 1 != len(seen) or any(
        earlier["source_user"] != later["target_user"] for earlier, later in zip(ordered[:-1], ordered[1:], strict=True)
    ):
        return None
    return ordered


async def read_active_dialogue(
    memory: Any, *, user_id: str, session_id: str, turn_id: str, event_id: str,
) -> ActiveDialogue | None:
    """Resolve one bounded chain using only explicit links and unique active originals."""
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        db.row_factory = aiosqlite.Row
        await db.execute("BEGIN")
        links = await _linear_edges(db, event_id)
        if links is None:
            return None
        count = (len(links) + 1) * 2
        if links:
            ids = list(dict.fromkeys(link[key] for link in links for key in _ENDPOINTS))
        else:
            ids = await memory.l1.list_active_event_ids_by_chat_sources(
                user_id=user_id, turn_ids=[turn_id], limit=count + 1,
            )
        if len(ids) != count or event_id not in ids:
            return None
        rows = await memory.l1.fetch_events(ids, user_id=user_id, session_id=session_id, source_filters=["chat"])
        if len(rows) != count or len({row.get("source_item_id") for row in rows}) != count:
            return None
        pairs = chat_turn_pairs(rows, user_id=user_id, session_id=session_id)
        if (len(pairs) != len(links) + 1 or turn_id not in pairs or pairs[turn_id][0]["event_id"] != event_id):
            return None
        if links:
            active = await memory.l1.list_active_event_ids_by_chat_sources(
                user_id=user_id, turn_ids=list(pairs), limit=count + 1,
            )
            if set(active) != set(ids):
                return None
        turns = tuple(sorted(pairs.values(), key=lambda pair: pair[0]["session_seq"]))
        for link, source, target in zip(links, turns[1:], turns[:-1], strict=True):
            if (
                not _ordered(source, target)
                or tuple(row["event_id"] for row in (*source, *target)) != tuple(link[key] for key in _ENDPOINTS)
                or source[0]["session_seq"] != link["source_seq"] or target[0]["session_seq"] != link["target_seq"]
            ):
                return None
        if not (await governed_chat_ids(db, rows)).issuperset(ids):
            return None
        return ActiveDialogue(
            turns, tuple(link["relation"] for link in links), await memory_clear_generation_on_connection(db),
        )


class ChatTurnLinkMixin:
    """Keep cross-turn navigation independent of optional L2 cognition."""

    memory_db_path: str
    l1: Any
    archives: Any
    _clear_barrier: Any
    _write_lock: Any

    async def store_chat_turn_links(
        self, *, user_id: str, session_id: str, links: Sequence[ChatTurnLink],
    ) -> int:
        """Resolve chat identities once, then commit only eligible original event references."""
        if not self.l1 or not user_id or not session_id or not links:
            return 0
        candidates = [
            link for link in links if link.relation in _RELATIONS
            and link.source_turn_id and link.target_turn_id and link.source_turn_id != link.target_turn_id
        ]
        if not candidates:
            return 0
        turns = list(dict.fromkeys(
            turn for link in candidates for turn in (link.source_turn_id, link.target_turn_id)
        ))
        async with self._clear_barrier.operation(), self._write_lock:
            # The provider's deletion selector unions session and turn matches.
            # Only request turns. An incomplete page cannot prove uniqueness.
            ids = await self.l1.list_active_event_ids_by_chat_sources(
                user_id=user_id, turn_ids=turns, limit=500,
            )
            if not ids or len(ids) >= 500:
                return 0
            rows = await self.l1.fetch_events(ids, user_id=user_id, session_id=session_id)
            pairs = chat_turn_pairs(rows, user_id=user_id, session_id=session_id)
            if len(pairs) < 2:
                return 0
            async with sqlite_connection_async(self.memory_db_path) as db:
                await db.execute("BEGIN IMMEDIATE")
                allowed = await governed_chat_ids(db, [row for pair in pairs.values() for row in pair])
                inserted = 0
                for link in candidates:
                    source = pairs.get(link.source_turn_id)
                    target = pairs.get(link.target_turn_id)
                    if not source or not target or not _ordered(source, target):
                        continue
                    endpoints = tuple(row["event_id"] for row in (*source, *target))
                    if not allowed.issuperset(endpoints):
                        continue
                    cursor = await db.execute(
                        """INSERT INTO chat_turn_links (
                            source_user,source_assistant,target_user,target_assistant,relation,source_seq,target_seq
                        ) VALUES (?,?,?,?,?,?,?) ON CONFLICT(source_user,target_user) DO NOTHING""",
                        (*endpoints, link.relation, source[0]["session_seq"], target[0]["session_seq"]),
                    )
                    inserted += cursor.rowcount
                await db.commit()
                return inserted

    async def linked_chat_events(
        self, *, user_id: str, event_ids: Sequence[str], limit_per_event: int = 1, is_local_llm: bool = False,
    ) -> dict[str, list[Row]]:
        """Reauthorize both turns and return each directly linked pair in user/assistant order."""
        if not self.l1 or not user_id or not event_ids or limit_per_event < 1:
            return {}
        async with self._clear_barrier.operation():
            links: list[tuple[str, aiosqlite.Row]] = []
            async with sqlite_connection_async(self.memory_db_path, profile="readonly") as db:
                db.row_factory = aiosqlite.Row
                for anchor in dict.fromkeys(event_ids):
                    rows = await db.execute_fetchall(_NEIGHBORS, {"anchor": anchor, "count": limit_per_event})
                    links.extend((anchor, row) for row in rows)
            if not links:
                return {}
            ids = list(dict.fromkeys(link[key] for _, link in links for key in _ENDPOINTS))
            originals = await self._chat_link_originals(ids, user_id=user_id, is_local_llm=is_local_llm)
            async with sqlite_connection_async(self.memory_db_path, profile="readonly") as db:
                await db.execute("BEGIN")
                allowed = await governed_chat_ids(db, list(originals.values()))
            result_rows: dict[str, list[Row]] = {}
            for anchor, link in links:
                endpoints = tuple(link[key] for key in _ENDPOINTS)
                if not allowed.issuperset(endpoints):
                    continue
                members = [originals[key] for key in endpoints]
                pairs = chat_turn_pairs(members, user_id=user_id, session_id=members[0]["session_id"])
                source = pairs.get(members[0]["turn_id"])
                target = pairs.get(members[2]["turn_id"])
                if not source or not target or not _ordered(source, target):
                    continue
                if (
                    tuple(row["event_id"] for row in (*source, *target)) != endpoints
                    or source[0]["session_seq"] != link["source_seq"]
                    or target[0]["session_seq"] != link["target_seq"]
                ):
                    continue
                earlier = anchor in endpoints[:2]
                result_rows.setdefault(anchor, []).extend(
                    {**row, "chat_relation": link["relation"], "chat_direction": "earlier" if earlier else "later"}
                    for row in (target if earlier else source)
                )
            return result_rows

    async def _chat_link_originals(
        self, ids: list[str], *, user_id: str, is_local_llm: bool,
    ) -> dict[str, Row]:
        retained = current_retained_scope()

        def accept(row: Row) -> bool:
            return bool(
                row.get("user_id") == user_id and row.get("source") == "chat"
                and (retained is None or retained.allows(row))
                and not should_exclude_event_from_llm(row, is_local_provider=is_local_llm)
            )

        originals: dict[str, Row] = {}
        # An active but ineligible row must never fall back to an older archive copy.
        for offset in range(0, len(ids), 100):
            batch = ids[offset:offset + 100]
            active = await self.l1.fetch_events(batch)
            originals.update((row["event_id"], row) for row in active if accept(row))
            active_ids = {row["event_id"] for row in active}
            missing = tuple(key for key in batch if key not in active_ids)
            if not missing:
                continue
            result = await self.archives.search(
                layer="l1", event_ids=missing, limit=len(missing), accept_l1=accept,
            )
            for item in result.items:
                if isinstance(item, ArchivedL1Evidence) and item.record_id in missing and accept(item.event):
                    originals[item.record_id] = {**item.event, "archived": True}
        return originals

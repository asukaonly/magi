"""Memory-owned evidence reads for quiet reflection and explicit watches."""

from collections.abc import Awaitable, Callable
import hashlib
import json
from typing import Any

from ..core.sqlite import sqlite_connection_async
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .history_governance import governed_history
from .chat_turn_links import is_chat_original
from .model_egress import MemoryModelEgress
from .reply_feedback import feedback_scope
from .use_context import native_chat, private_original
from .source_event_governance import source_event_derivation_block_ids
from .l2.corrections.repository import MemoryCorrectionRepository
from .l2.entities.identity_evidence import identity_revisions
from .l1.maintenance_contracts import EvidenceBackfillQuery


def evidence_digest(event: dict[str, Any]) -> str:
    payload = {key: event.get(key) for key in (
        "event_id", "content", "user_id", "source", "timestamp", "author_type", "metadata_json",
    )}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def journal_digest(event: dict[str, Any]) -> str:
    """Bind provenance as well as the source text without changing watch receipts."""
    scope = [event.get(key) for key in (
        "event_type", "source_item_id", "session_id", "turn_id", "memory_domain", "l1_retrieval_scope",
        "idempotency_key", "evidence_status", "evidence_class",
    )]
    if event.get("_identity_revisions"):
        scope.append(event["_identity_revisions"])
    return hashlib.sha256(json.dumps([evidence_digest(event), scope]).encode()).hexdigest()


class ReflectionEvidenceReader:
    digest = staticmethod(evidence_digest)

    def __init__(self, memory: Any) -> None:
        self.memory = memory

    async def watch_sources(self, user_id: str) -> list[str]:
        """Expose only saved source labels with material belonging to this owner."""
        if not user_id or self.memory.l1 is None:
            return []
        l1 = self.memory.l1
        summaries = await l1.summarize_event_sources(cognition_eligible=True)
        sources = []
        for source in sorted({row["source"] for row in summaries if row.get("source")}):
            rows = await l1.query_events(
                user_id=user_id, cognition_eligible=True, source_filters=[source], limit=1,
                include_embedding_fields=False, l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
            )
            if rows:
                sources.append(source)
        return sources

    async def watch_position(self) -> int:
        """Freeze the active repository's ingestion boundary before a new window."""
        if self.memory.l1 is None:
            raise RuntimeError("Attention watch memory is unavailable")
        await self.memory.l1.initialize()
        return int(await self.memory.l1.event_repository.event_scan_high_water())

    async def watch_pending(self, user_id: str, sources: list[str], *, after: int) -> bool:
        """Detect arrivals during generation without releasing new material to the provider."""
        through = await self.watch_position()
        if through <= after:
            return False
        return bool(await self.memory.l1.event_repository.scan_evidence_backfill(
            EvidenceBackfillQuery(user_id=user_id, source_filters=tuple(sources)), after=after, through=through, limit=1,
        ))

    async def watch_changes(
        self, user_id: str, sources: list[str], *, started_at: float, after: int,
    ) -> tuple[list[tuple[int, dict]], int, bool]:
        """Scan by durable insertion order while preserving the capture-time grant."""
        if not user_id or not sources:
            raise ValueError("A watch requires an owner and sources")
        through = await self.watch_position()
        if through <= after:
            return [], after, False
        query = EvidenceBackfillQuery(user_id=user_id, source_filters=tuple(sources))
        repository = self.memory.l1.event_repository
        eligible: list[tuple[int, dict]] = []
        # One extra eligible record proves a backlog without consuming it.
        # Bound local work independently from the model's evidence budget.
        for _ in range(8):
            page = await repository.scan_evidence_backfill(query, after=after, through=through, limit=32)
            ids = []
            previous = after
            for item in page:
                if item.record is None or not previous < item.sequence <= through:
                    raise RuntimeError("Cannot establish the watch event position")
                previous = item.sequence
                event = item.record.event
                if event.created_at >= started_at and event.cognition_eligible and event.author_type != "assistant":
                    ids.append(item.event_id)
            current = {row["event_id"]: row for row in await self.current(user_id, ids)} if ids else {}
            for item in page:
                row = current.get(item.event_id)
                if row and row["source"] in sources and row.get("author_type") != "assistant":
                    if len(eligible) == 24:
                        return eligible, after, True
                    eligible.append((item.sequence, row))
                after = item.sequence
            if len(page) < 32 or after == through:
                return eligible, through, False
        return eligible, after, True

    async def governance_revision(self) -> str:
        # Any correction invalidates old interpretations before their next read.
        async with sqlite_connection_async(self.memory.memory_db_path) as db:
            cursor = await db.execute("SELECT subject_key, revision FROM memory_subject_revisions ORDER BY subject_key")
            return hashlib.sha256(json.dumps([tuple(row) for row in await cursor.fetchall()]).encode()).hexdigest()

    async def recent(self, user_id: str, *, limit: int = 60, query: str | None = None) -> list[dict]:
        if self.memory.l1 is None:
            return []
        rows = await self.memory.l1.query_events(
            user_id=user_id, cognition_eligible=True, query=query, limit=limit,
            order_by="created_at_desc", include_embedding_fields=False,
        )
        return await self._allowed(rows, user_id)

    async def last_chat_at(self, user_id: str) -> float:
        if self.memory.l1 is None:
            return 0
        rows = await self.memory.l1.query_events(user_id=user_id, source_filters=["chat"], limit=1,
                                                order_by="created_at_desc", include_embedding_fields=False)
        return float(rows[0].get("created_at") or rows[0]["timestamp"]) if rows else 0

    async def current(self, user_id: str, identities: list[str]) -> list[dict]:
        if self.memory.l1 is None:
            return []
        rows = []
        for identity in dict.fromkeys(identities):
            event = await self.memory.l1.get_user_visible_event(identity)
            if event:
                rows.append(event)
        return await self._allowed(rows, user_id)

    async def _allowed(self, rows: list[dict], user_id: str) -> list[dict]:
        async with sqlite_connection_async(self.memory.memory_db_path) as db:
            blocked = await source_event_derivation_block_ids(db, [row["event_id"] for row in rows])
        blocked.update(await MemoryCorrectionRepository(self.memory.memory_db_path).active_correction_evidence_event_ids(
            row["event_id"] for row in rows
        ))
        # These background inputs may reach separate generation, review, sharing
        # and embedding recipients. They are not bound to one local endpoint.
        policy = MemoryModelEgress.for_adapter(None)
        return [row for row in rows if row.get("user_id") == user_id and private_original(row, user_id)
                and row.get("cognition_eligible") and row["event_id"] not in blocked
                and row.get("memory_domain") not in {"runtime_telemetry", "system_control"}
                and row.get("content") and not row.get("deleted_at") and policy.allows(row)]


def _journal_eligible(row: dict[str, Any]) -> bool:
    """Only the original, scoped relationship receipt can bypass global cognition exclusion."""
    scope = feedback_scope(row.get("metadata_json"))
    if scope == "turn":
        return False
    if scope == "relationship":
        return bool(
            row.get("memory_domain") == "interaction"
            and row.get("evidence_class") == "user_request"
            and row.get("l1_retrieval_scope") == "conversation_only"
            and row.get("turn_id") and row.get("session_id")
            and is_chat_original(row, role="user")
        )
    return bool(row.get("cognition_eligible"))


class JournalEvidenceReader(ReflectionEvidenceReader):
    """Check individual originals on every use. Leave watch revisions independent."""

    async def recent(
        self, user_id: str, *, limit: int = 60, query: str | None = None,
        admit: Callable[[dict], Awaitable[bool]] | None = None,
    ) -> list[dict]:
        """Check participation before filling the input budget, within a bounded scan."""
        if self.memory.l1 is None or limit <= 0:
            return []
        selected: list[dict] = []
        seen: set[str] = set()
        page_size = 60
        # Imported and device records are excluded in storage. Interleaved private
        # conversations can require several pages, even for a small prompt.
        for page in range(4):
            rows = await self.memory.l1.query_events(
                user_id=user_id, source_filters=["chat"], query=query,
                l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES), limit=page_size,
                offset=page * page_size, order_by="created_at_desc", include_embedding_fields=False,
            )
            if not rows:
                break
            for row in await self._allowed(rows, user_id):
                if row["event_id"] in seen:
                    continue
                seen.add(row["event_id"])
                if admit is None or await admit(row):
                    selected.append(row)
                    if len(selected) == limit:
                        return selected
            if len(rows) < page_size:
                break
        return selected

    async def governance_revision(self) -> str:
        """Fence clears and changes that cannot be scoped to individual originals."""
        async with sqlite_connection_async(self.memory.memory_db_path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT 'generation', generation, '' FROM memory_clear_state WHERE singleton_id=1
                UNION ALL SELECT 'identity', operation_id, request_fingerprint FROM entity_identity_operations o
                  WHERE NOT EXISTS (SELECT 1 FROM entity_identity_evidence e
                                    WHERE e.operation_id=o.operation_id AND e.event_digest='')
                UNION ALL SELECT 'erased', entity_id, created_at FROM entity_identity_tombstones t
                  WHERE NOT EXISTS (SELECT 1 FROM memory_projection_blocks b
                                    WHERE b.target_id=t.entity_id AND b.operation_id=t.operation_id
                                      AND b.block_kind='entity_projection')
                UNION ALL SELECT 'unscoped', c.correction_id, c.state FROM memory_corrections c
                  WHERE c.transition_cancelled_at IS NULL AND NOT EXISTS (
                    SELECT 1 FROM memory_correction_evidence_events e WHERE e.correction_id=c.correction_id)
                ORDER BY 1,2,3"""
            )
        if not any(row[0] == "generation" for row in rows):
            raise RuntimeError("Missing memory clear generation")
        return hashlib.sha256(json.dumps([tuple(row) for row in rows]).encode()).hexdigest()

    async def current(self, user_id: str, identities: list[str]) -> list[dict]:
        if self.memory.l1 is None or not identities:
            return []
        rows = []
        keys = list(dict.fromkeys(identities))
        for index in range(0, len(keys), 500):
            rows.extend(await self.memory.l1.fetch_events(
                keys[index:index + 500], user_id=user_id,
                l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
            ))
        return await self._allowed(rows, user_id)

    async def _allowed(self, rows: list[dict], user_id: str) -> list[dict]:
        # The same durable barriers cover the event, turn, session, business
        # identity and occurrence time even before external cleanup finishes.
        eligible = [row for row in rows if row.get("user_id") == user_id and native_chat(row)
                    and private_original(row, user_id) and row.get("author_type") in {"user", "assistant"}
                    and _journal_eligible(row) and row.get("content")
                    and row.get("memory_domain") not in {"runtime_telemetry", "system_control"}
                    and row.get("l1_retrieval_scope") in USER_VISIBLE_L1_RETRIEVAL_SCOPES
                    and not row.get("deleted_at")]
        policy = MemoryModelEgress.for_adapter(None)
        allowed = [row for row in await governed_history(self.memory, eligible)
                   if row["correction_status"] == "uncorrected" and policy.allows(row)]
        if allowed:
            async with sqlite_connection_async(self.memory.memory_db_path, profile="readonly") as db:
                changes = await identity_revisions(db, (row["event_id"] for row in allowed))
            for row in allowed:
                row["_identity_revisions"] = changes.get(row["event_id"], [])
        return allowed

    async def user_confirmations(
        self, user_id: str, groups: set[tuple[str, ...]],
    ) -> dict[tuple[str, ...], dict]:
        """Resolve acceptance references to first-hand governed words in the same turn.

        The post-turn receipt identifies the accepted reply, not the user event.
        Projection can lag acceptance. A missing original withholds the derived
        text without destroying the stored confirmation.
        """
        from .retained_governance import blocked_source_references
        from .source_event_governance import chat_session_source_reference

        if not groups or self.memory.l1 is None:
            return {}
        refs = tuple({ref for group in groups for ref in group})
        async with sqlite_connection_async(self.memory.memory_db_path, profile="readonly") as db:
            blocked = await blocked_source_references(db, refs)
        if "*" in blocked:
            return {}
        pending = {g for g in groups if len(g) >= 2 and blocked.isdisjoint(g)}
        if not pending:
            return {}
        turn_ids = list({g[0] for g in pending})
        keys: list[str] = []
        while True:
            batch = await self.memory.l1.list_active_event_ids_by_chat_sources(
                user_id=user_id, turn_ids=turn_ids, after_event_id=keys[-1] if keys else "", limit=500,
            )
            if not batch:
                break
            keys.extend(batch)
            if len(batch) < 500:
                break
        by_turn: dict[tuple[str, str], list[dict]] = {}
        for row in await self.current(user_id, keys):
            if row["source"] != "chat" or not row.get("turn_id") or not row.get("session_id"):
                continue
            session = chat_session_source_reference(user_id=user_id, session_id=row["session_id"])
            by_turn.setdefault((row["turn_id"], session), []).append(row)
        result = {}
        for group in pending:
            events = by_turn.get((group[0], group[1]), [])
            users = [event for event in events if event["author_type"] == "user"]
            if len(users) != 1:
                continue
            if len(group) > 2 and not any(event["author_type"] == "assistant"
                                          and event.get("source_item_id") in group[2:] for event in events):
                continue
            result[group] = users[0]
        return result

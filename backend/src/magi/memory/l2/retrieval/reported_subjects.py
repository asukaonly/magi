"""Read subject attribution separately from the grounded claim write ledger."""

from ....core.sqlite import sqlite_connection_async
from ..storage.database import CognitionDatabase


class ReportedSubjectQueries:
    """Resolve owner reports without changing personal fact slots or claim identity."""

    def __init__(self, database: CognitionDatabase) -> None:
        self._database = database

    async def reported_subjects(
        self, *, user_id: str, event_ids: list[str],
    ) -> dict[str, tuple[str, float | None, float | None]]:
        """Return only unambiguous subject bindings local to one authorized original.

        A statement that depends on another message cannot borrow that message's
        identity. Never derive the author or a stable preference from the Claim.
        """
        ids = list(dict.fromkeys(event_ids))
        if not user_id or not ids or len(ids) > 500:
            return {}
        await self._database.initialize()
        async with sqlite_connection_async(self._database.db_path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                f"""
                SELECT e.event_id, r.entity_id, c.fact_valid_from, c.fact_valid_to
                FROM l2_claim_evidence e
                JOIN l2_grounded_claims c ON c.claim_id = e.claim_id
                LEFT JOIN l2_claim_entity_refs r ON r.claim_id = c.claim_id
                    AND r.ref_role = 'subject' AND r.invalidated_at IS NULL
                WHERE e.event_id IN ({",".join("?" for _ in ids)})
                    AND e.link_role = 'supporting' AND e.author_type = 'user'
                    AND c.user_id = ? AND c.availability = 'active'
                    AND NOT EXISTS (
                        SELECT 1 FROM l2_claim_evidence x
                        WHERE x.claim_id = e.claim_id AND x.event_id <> e.event_id
                    )
                """,
                (*ids, user_id),
            )
        candidates: dict[str, set[tuple[str | None, float | None, float | None]]] = {}
        for event_id, entity, start, end in rows:
            candidates.setdefault(event_id, set()).add((entity, start, end))
        result: dict[str, tuple[str, float | None, float | None]] = {}
        for event_id, bindings in candidates.items():
            if len(bindings) == 1:
                entity, start, end = next(iter(bindings))
                if entity and entity.startswith("person:") and entity != f"person:{user_id}":
                    result[event_id] = (entity, start, end)
        return result

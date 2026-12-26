"""Keep a named third party's L2 claims attached to the authorized reporter."""

from __future__ import annotations

import sqlite3
from typing import Any

from ..evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ..statements import ReportedSubject, private_statement, reported_by_owner
from ..use_context import current_use
from .correction_evidence_governance import decide_l1_correction_evidence
from .l2_knowledge_retriever import is_evidence_free_governed_user_correction, parse_evidence_ids
from .models import RetrievalPayload, RetrievalQuery


async def govern_reported_claims(memory: Any, payload: RetrievalPayload, request: RetrievalQuery) -> None:
    """Check every original before presenting a private report about another person."""
    from ..recall_events import recall_event_filter

    use = current_use()
    if use is None:
        return
    groups = (
        (payload.l2_relationships, "subject_id", "evidence_event_ids"),
        (payload.l2_assertions, "entity_id", "evidence_events"),
    )
    if not use.permits_private(request.user_id):
        for rows, _, _ in groups:
            rows.clear()
        return
    ids: dict[str, None] = {}
    for rows, field, refs in groups:
        for row in rows:
            if str(row.get(field)).startswith("person:"):
                ids.update(dict.fromkeys(parse_evidence_ids(row.get(refs))))
    allowed: set[str] = set()
    if ids:
        accept = recall_event_filter(request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
        reader = getattr(getattr(memory, "l1", None), "fetch_events", None)
        if callable(reader) and len(ids) <= 500:
            try:
                originals = await reader(list(ids))
                decision = await decide_l1_correction_evidence(memory, list(ids))
                if not decision.drop_all:
                    for event in originals:
                        if not accept(event) or event["event_id"] in decision.blocked_event_ids:
                            continue
                        source = private_statement(event, owner_id=use.owner_id)
                        if source and source.author_role == "owner":
                            allowed.add(source.event_id)
            except (sqlite3.Error, OSError, RuntimeError):
                allowed.clear()
        await use.recheck()
    for rows, field, refs in groups:
        admitted = []
        for row in rows:
            subject = str(row.get(field))
            if not subject.startswith("person:"):
                admitted.append(row)
                continue
            lineage = parse_evidence_ids(row.get(refs))
            if lineage:
                if not allowed.issuperset(lineage):
                    continue
            elif not is_evidence_free_governed_user_correction(row):
                continue
            report = reported_by_owner(use.owner_id, ReportedSubject(subject, None, None))
            admitted.append({**row, "statement_attribution": report})
        rows[:] = admitted

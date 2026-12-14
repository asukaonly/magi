"""Apply explicit timeline choices through the governed memory ports."""

from __future__ import annotations

from typing import Any

from ...memory.application_errors import MemoryApplicationError
from ...memory.l2.experiences.authority import authorized
from ...memory.l2.experiences.curation import invalid, require_version, unavailable
from ...memory.l2.experiences.curation_reader import ExperienceReader
from ...memory.personal_history import PersonalHistory

Row = dict[str, Any]


class Curation:
    def __init__(self, history: PersonalHistory):
        self.history = history
        self.reader = ExperienceReader(history)
        self.store = self.reader.store

    async def times(self, ids: list[str]) -> dict[str, float]:
        originals = await authorized(self.history, ids)
        return {key: event["timestamp"] for key, event in originals.items()}

    async def start(self, request_id: str, body: Row) -> Row:
        previous = await self.store.replayed(request_id, ["draft", body])
        if previous:
            return await self.reader.draft(previous)
        ids = body.get("event_ids") or []
        query = body.get("query_text") or ""
        target = body.get("target_experience_id")
        if target:
            await self.reader.detail(target)
        if not ids:
            if not query or body.get("suggestion_id"):
                raise invalid("Select events or specify a query")
            start, end = body.get("time_start"), body.get("time_end")
            if start is not None and end is not None and start >= end:
                raise invalid("Invalid time range")
            events, more, partial = await self.history.page(
                query=query, start=start, end=end, limit=100
            )
            if not events:
                raise unavailable()
            if more or partial:
                raise invalid("Narrow this query or choose records in history")
            ids = [item["event_id"] for item in events]
        elif query:
            raise invalid("Use either an explicit selection or a query")
        if body.get("suggestion_id") or body.get("input_fingerprint"):
            from .suggestions import verify_suggestion

            ids = await verify_suggestion(self.history, body)
        elif body.get("include_related"):
            raise invalid("Expansion requires a current suggestion")
        key = await self.store.create_draft(request_id, body, await self.times(ids))
        return await self.reader.draft(key)

    async def edit(
        self, key: str, expected: float | None, edits: Row, request_id: str | None = None
    ) -> Row:
        draft, originals = await self.reader.draft_inputs(key)
        if edits.get("target_experience_id"):
            await self.reader.detail(edits["target_experience_id"])
        await self.store.edit(
            key,
            expected,
            edits,
            {ref: row["timestamp"] for ref, row in originals.items()},
            request_id,
        )
        return await self.reader.draft(key)

    async def confirm(self, key: str, expected: float | None, request_id: str) -> Row:
        existing = await self.store.completed(key, expected, request_id)
        if existing:
            return await self.reader.detail(existing)
        try:
            draft, originals = await self.reader.draft_inputs(key)
        except MemoryApplicationError:
            existing = await self.store.completed(key, expected, request_id)
            if existing:
                return await self.reader.detail(existing)
            raise
        require_version(expected, draft["revision"])
        from .suggestions import verify_draft

        verified, pairs = await verify_draft(self.history, draft, originals)
        target = await self.store.confirm(
            key,
            expected,
            request_id,
            {ref: row["timestamp"] for ref, row in originals.items()},
            verified_fingerprint=verified,
            verified_pairs=pairs,
        )
        return await self.reader.detail(target)

    async def discard(self, key: str, expected: float | None) -> Row:
        await self.reader.draft(key)
        await self.store.discard(key, expected)
        return {"ok": True}

    async def annotate(self, key: str, expected: str | None, edits: Row) -> Row:
        await self.reader.detail(key)
        await self.store.annotate(key, expected, edits)
        return await self.reader.detail(key)

    async def apply(self, key: str, request_id: str, body: Row) -> Row:
        action = body["action"]
        if action == "delete" and await self.store.replayed(request_id, ["apply", key, body]):
            return {"ok": True}
        item = await self.reader.detail(key, hidden=action == "unhide")
        ids = body.get("event_ids") or []
        if action in {"add", "restore", "remove"} and not ids:
            raise invalid("An explicit selection is required")
        if action == "chapters" and body.get("chapters") is None:
            raise invalid("Chapters must be specified")
        if action == "add" and item["progress"] != "ongoing":
            raise invalid("Reopen the experience first")
        await self.store.apply(
            key=key, request_id=request_id, command=body, times=await self.times(ids) if ids else {}
        )
        return {"ok": True}

    async def review(self, key: str, request_id: str, body: Row) -> Row:
        from ...i18n import llm_language_label
        from ...memory.l3.curated_reviews import ReviewStore

        reviews = ReviewStore(self.store.path, self.store.owner)
        await self.reader.detail(key)
        action = body["action"]
        if action == "request":
            task = await reviews.request(self.history, key, request_id, body, llm_language_label())
            return {"ok": True, "task_id": task}
        command = {**body, "action": action + "_review"}
        if await self.store.replayed(request_id, ["apply", key, command]):
            return {"ok": True}
        content = None
        if action == "accept":
            preview = (await reviews.preview(self.history, key)).get("review_preview")
            if not preview:
                raise unavailable()
            require_version(body.get("preview_id"), preview["preview_id"])
            content = preview["content"]
        await self.store.apply(
            key=key, request_id=request_id, command=command, times={}, review=content
        )
        return {"ok": True}

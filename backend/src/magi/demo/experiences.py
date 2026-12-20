"""Translate a fictional edition's explicit selections into timeline curation commands."""

from __future__ import annotations

from typing import Any

from ..memory.personal_history import PersonalHistory
from ..timeline.experiences.application import Curation

Row = dict[str, Any]


def _chapter(key: str, title: str, text: str, refs: list[str]) -> Row:
    return {"chapter_id": key, "title": title, "summary": text, "event_ids": refs}


class DemoExperiences:
    """Keep the edition's stable names local to one serialized, disposable session."""

    def __init__(self, history: PersonalHistory, content: Row) -> None:
        self._curation = Curation(history)
        self._saved = content["saved"]
        self._offers = {offer["id"]: offer for offer in content["suggestions"]}
        self._keys: dict[str, str] = {}
        self._accepted: set[str] = set()

    def edition_id(self, stored_id: str) -> str:
        """Translate a timeline link back to its edition key, even for shared originals."""
        for key, value in self._keys.items():
            if value == stored_id:
                return key
        raise ValueError("Unknown stored experience")

    async def _apply(self, item: Row, request_id: str, action: str, **edits: Any) -> None:
        await self._curation.apply(
            item["experience_id"],
            request_id,
            {
                "action": action,
                "expected_structure_revision": item["structure_revision"],
                "expected_decision_revision": item["decision_revision"],
                **edits,
            },
        )

    async def _create(self, key: str, title: str, chapters: list[Row], *, completed: bool) -> None:
        refs = [ref for chapter in chapters for ref in chapter["event_ids"]]
        draft = await self._curation.start(f"draft/{key}", {"event_ids": refs})
        draft = await self._curation.edit(draft["draft_id"], draft["revision"], {"title": title})
        item = await self._curation.confirm(draft["draft_id"], draft["revision"], f"confirm/{key}")
        await self._apply(item, f"chapters/{key}", "chapters", chapters=chapters)
        if completed:
            item = await self._curation.reader.detail(item["experience_id"])
            await self._apply(item, f"complete/{key}", "complete")
        self._keys[key] = item["experience_id"]

    async def seed(self) -> None:
        """Replay the saved experiences only. Suggestions require explicit acceptance."""
        for album in self._saved:
            key = album["id"]
            if key in self._keys:
                continue
            chapters = [
                _chapter(f"{key}/{i}", chapter["title"], chapter["text"], chapter["refs"])
                for i, chapter in enumerate(album["chapters"])
            ]
            await self._create(
                key, album["title"], chapters, completed=album["status"] == "completed"
            )

    async def accept(self, suggestion_id: str) -> None:
        """Apply only the edition's listed originals, never the surrounding context."""
        if suggestion_id in self._accepted:
            return
        offer = self._offers.get(suggestion_id)
        if not offer:
            raise ValueError("Unknown experience suggestion")
        refs = offer["refs"]
        if offer["kind"] == "append":
            key = self._keys[offer["target"]]
            item = await self._curation.reader.detail(key)
            await self._apply(item, f"add/{suggestion_id}", "add", event_ids=refs)
            item = await self._curation.reader.detail(key)
            chapter = _chapter(suggestion_id, offer["text"], "", refs)
            await self._apply(
                item, f"append/{suggestion_id}", "chapters", chapters=[*item["chapters"], chapter]
            )
        elif offer["kind"] == "new":
            chapter = _chapter(suggestion_id, offer["title"], "", refs)
            await self._create(suggestion_id, offer["title"], [chapter], completed=False)
        else:
            raise ValueError("Unsupported experience suggestion")
        self._accepted.add(suggestion_id)

    async def list(self) -> list[Row]:
        """Recheck visibility and read titles, progress and chapters from the real store."""
        albums = []
        for key, stored_id in self._keys.items():
            item = await self._curation.reader.detail(stored_id)
            albums.append(
                {
                    "id": key,
                    "title": item["display_title"],
                    "status": item["progress"],
                    "chapters": [
                        {"title": c["title"], "text": c["summary"], "refs": c["event_ids"]}
                        for c in item["chapters"]
                    ],
                }
            )
        return albums

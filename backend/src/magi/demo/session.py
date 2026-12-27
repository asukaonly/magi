"""One disposable reading session. Only named prompts and decisions can change it."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from secrets import token_hex

from ..memory.personal_history import HistoryChanged, PersonalHistory
from .content import Edition, Row
from .experiences import DemoExperiences


class InvalidSelection(Exception):
    """The request is not an available selection in this edition."""


class Conflict(Exception):
    """The caller must reload the current view before retrying."""


class Session:
    """Keep authored material, conversation state and real historical reads distinct."""

    def __init__(self, edition: Edition, history: PersonalHistory, albums: DemoExperiences) -> None:
        self.edition = edition
        self.history = history
        self.albums = albums
        self.records = {r["id"]: r for r in edition.records}
        self.decisions: dict[str, str] = {}
        self.answers: dict[str, Row] = {}
        self.revision = token_hex(16)
        self._counts = Counter(r["at"][:10] for r in edition.records)

    def _available(self, prompt: Row) -> bool:
        if guard := prompt.get("requires"):
            key, expected = guard.split(".")
            branch = self.edition.branches[key]
            if self.decisions.get(key, branch["initial"]) != expected:
                return False
            # The decision itself supplies the context when made from the review list.
            if (
                prompt.get("after")
                and self.edition.dialogues[prompt["after"]].get("requires") == f"{key}.waiting"
            ):
                return True
        return not prompt.get("after") or prompt["after"] in self.answers

    def controls(self) -> dict[str, list[Row]]:
        actions = {
            key: [{k: a[k] for k in ("to", "title")} for a in branch["actions"]]
            for key, branch in self.edition.branches.items()
            if key not in self.decisions
        }
        for offer in self.edition.experiences["suggestions"]:
            key = offer["id"]
            if key not in self.decisions and key not in actions:
                actions[key] = [{"to": "accepted"}, {"to": "dismissed"}]
        return actions

    def state(self) -> Row:
        prompts = [
            {"id": q["id"], "user": q["user"], "after": q.get("after")}
            for q in self.edition.dialogues.values()
            if self._available(q)
        ]
        return {
            "edition": self.edition.manifest,
            "mode": "offline_sample",
            "answers": "scripted",
            "search": "local_keyword",
            "days": [{"date": d, "count": self._counts[d]} for d in self.edition.days],
            "stories": self.edition.stories,
            "prompts": prompts,
            "actions": self.controls(),
            "decisions": dict(self.decisions),
            "transcript": list(self.answers.values()),
        }

    def memories(self) -> Row:
        return {
            "items": [m for m in self.edition.memories if m["id"] not in self.decisions],
            "entities": self.edition.entities,
            "recaps": self.edition.recaps,
            "origin": "curated",
        }

    async def experiences(self) -> Row:
        saved = await self.albums.list()
        # Use each visible member's local day, including chapters added during this visit.
        for album in saved:
            for chapter in album["chapters"]:
                days = [self.records[key]["at"][:10] for key in chapter["refs"]]
                chapter["start"], chapter["end"] = min(days), max(days)
        return {
            "saved": saved,
            "suggestions": [
                {k: v for k, v in item.items() if k != "exclude"}
                for item in self.edition.experiences["suggestions"]
                if item["id"] not in self.decisions
            ],
        }

    async def evidence(self, ids: list[str]) -> list[Row]:
        """Fail closed even if the book still contains an unavailable original."""
        keys = list(dict.fromkeys(ids))
        if not keys or any(k not in self.records or k in self.edition.turns for k in keys):
            raise InvalidSelection
        rows = await self.history.originals(keys)
        if {row["event_id"] for row in rows} != set(keys):
            raise Conflict
        return [self.records[key] for key in keys]

    async def _with_replies(self, selected: list[Row]) -> list[Row]:
        await self.evidence([r["id"] for r in selected if r["id"] not in self.edition.turns])
        return [
            {**row, "refs": self.edition.turns[row["id"]]}
            if row["id"] in self.edition.turns
            else row
            for row in selected
        ]

    async def thread(self, key: str) -> list[Row]:
        if key not in self.edition.manifest["threads"]:
            raise InvalidSelection
        return await self._with_replies([r for r in self.edition.records if r.get("thread") == key])

    async def timeline(self, day: str, scale: str) -> Row:
        from .timeline import viewport

        if day not in self.edition.days:
            raise InvalidSelection
        selected = [r for r in self.edition.records if r["at"][:10] == day]
        return {
            "date": day,
            "scale": scale,
            "records": await self._with_replies(selected) if selected else [],
            "recaps": [
                r
                for r in self.edition.recaps
                if r["id"].startswith(scale + "-") and r["start"] <= day <= r["end"]
            ],
            "viewport": await viewport(
                self.history, self.edition, day, scale, experience_id=self.albums.edition_id
            ),
        }

    async def search(
        self,
        *,
        query: str,
        source: str | None,
        start: str | None,
        end: str | None,
        limit: int,
        cursor: str | None,
    ) -> Row:
        dates = self.edition.days
        first, last = start or dates[0], end or dates[-1]
        if (
            first not in dates
            or last not in dates
            or first > last
            or (source is not None and source not in self.edition.manifest["sources"])
        ):
            raise InvalidSelection
        try:
            rows, token, partial = await self.history.page(
                query=query.strip(),
                source_type=source,
                start=self.edition.midnight(date.fromisoformat(first)).timestamp(),
                end=self.edition.midnight(date.fromisoformat(last) + timedelta(days=1)).timestamp(),
                limit=limit,
                cursor=cursor,
            )
        except HistoryChanged as exc:
            raise Conflict from exc
        return {
            "records": [self.records[r["event_id"]] for r in rows],
            "next_cursor": token,
            "partial": partial,
        }

    async def ask(self, key: str) -> Row:
        prompt = self.edition.dialogues.get(key)
        if not prompt:
            raise InvalidSelection
        if not self._available(prompt):
            raise Conflict
        return await self._turn(prompt)

    async def _turn(self, prompt: Row) -> Row:
        key = prompt["id"]
        ids = [k for part in prompt["parts"] for k in part.get("refs", [])]
        evidence = await self.evidence(ids) if ids else []
        turn = {"id": key, "user": prompt["user"], "parts": prompt["parts"], "origin": "scripted"}
        # A bounded transcript of visited prompts, not a second source of facts.
        self.answers.pop(key, None)
        self.answers[key] = turn
        return {"turn": turn, "evidence": evidence}

    async def decide(self, key: str, action: str) -> Row:
        if key in self.decisions:
            raise Conflict
        if action not in {a["to"] for a in self.controls().get(key, [])}:
            raise InvalidSelection
        branch = self.edition.branches.get(key)
        choice: Row = (
            next((a for a in branch["actions"] if a["to"] == action), {}) if branch else {}
        )
        if action == "accepted":
            await self.albums.accept(key)
        result = {"id": key, "decision": action, "effect": choice.get("effect")}
        if "input" in choice:
            # Only this explicit action speaks the scripted clarification for the user.
            prompt = self.edition.dialogues[choice["input"]]
            if prompt["requires"] != f"{key}.{action}":
                raise ValueError("Unexpected sample clarification")
            result.update(await self._turn(prompt))
        self.decisions[key] = action
        return result

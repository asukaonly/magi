"""Read the shipped fictional edition. Never resolve content from a user profile."""

from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..utils.demo_resources import BOOKS, DAYS, EDITION_DIR

Row = dict[str, Any]


@dataclass(frozen=True)
class Edition:
    manifest: Row
    days: list[str]
    records: list[Row]
    stories: list[Row]
    dialogues: dict[str, Row]
    turns: dict[str, list[str]]
    branches: dict[str, Row]
    memories: list[Row]
    entities: list[Row]
    experiences: Row
    recaps: list[Row]

    def midnight(self, day: date) -> datetime:
        """Start a travel day in the departure zone, independent of the host clock."""
        for change in reversed(self.manifest["zones"]):
            midnight = datetime.combine(day, time.min, ZoneInfo(change["zone"]))
            if datetime.fromisoformat(change["since"]) <= midnight:
                return midnight
        raise ValueError("Missing sample calendar zone")


def _directory() -> Path:
    if getattr(sys, "frozen", False):
        bundle = getattr(sys, "_MEIPASS", None)
        if not bundle:
            raise ValueError("Missing sample bundle")
        return Path(bundle) / EDITION_DIR
    return Path(__file__).resolve().parents[4] / EDITION_DIR


def _read(root: Path, name: str) -> Any:
    path = root / name
    if path.resolve(strict=True) != path or path.stat().st_size > 1024 * 1024:
        raise ValueError("Invalid sample resource")
    return json.loads(path.read_text(encoding="utf-8"))


def load_edition() -> Edition:
    """Load a bounded, build-owned file set. Exclude author notes before indexing."""
    root = _directory()
    books = {name: _read(root, f"{name}.json") for name in BOOKS}
    meta = books["manifest"]
    if (meta["schema"], meta["id"], meta["fictional"], meta["days"]) != (
        1,
        "cheng-90",
        True,
        list(DAYS),
    ):
        raise ValueError("Unexpected sample manifest")
    meta.pop("editorial")
    days = [day for name in DAYS for day in _read(root, name)]
    start = date.fromisoformat(meta["begins"])
    dates = [(start + timedelta(days=i)).isoformat() for i in range(90)]
    if [day["date"] for day in days] != dates or meta["as_of"][:10] != dates[-1]:
        raise ValueError("Invalid sample clock")
    records = []
    for day in days:
        for record in day["records"]:
            if record["at"][:10] != day["date"]:
                raise ValueError("Misplaced sample record")
            record.pop("shot", None)
            records.append(record)
    if (
        len({r["id"] for r in records}) != 1200
        or Counter(r["source"] for r in records) != meta["sources"]
    ):
        raise ValueError("Incomplete sample edition")
    turns = {row["reply"]: row["refs"] for row in books["turns"]}
    replies = {r["id"] for r in records if r["source"] == "chat" and r["role"] == "assistant"}
    if len(replies) != 60 or replies != turns.keys():
        raise ValueError("Unexpected sample conversation context")
    for story in books["stories"]:
        story.pop("boundary")
    for memory in books["memories"]:
        memory.pop("limit", None)
    return Edition(
        manifest=meta,
        days=dates,
        records=records,
        stories=books["stories"],
        dialogues={q["id"]: q for q in books["dialogues"]},
        turns=turns,
        branches={b["id"]: b for b in books["branches"]},
        memories=books["memories"],
        entities=books["entities"],
        experiences=books["experiences"],
        recaps=books["recaps"],
    )

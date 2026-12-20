"""Frozen scenes and scoring helpers. No model calls at import time."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path

SLUGS = ("echo_ai_assistant", "seven_hacker", "sumen_listener", "sichen")
SCENES = json.loads(Path(__file__).with_name("scenes.json").read_text(encoding="utf-8"))
# One example per category, selected before generating answers.
PROBES = ("01", "03", "05", "07", "09", "11", "13", "15", "18", "20")


def jobs(scene_ids: list[str], rounds: int) -> list[tuple[int, dict, str]]:
    """Shuffle within rounds without mixing the histories of different runs."""
    if rounds < 1 or set(scene_ids) - {s["id"] for s in SCENES}:
        raise ValueError("Invalid round count or scene selection")
    out = []
    for index in range(1, rounds + 1):
        batch = [
            (index, s, slug) for s in SCENES if s["id"] in scene_ids for slug in SLUGS
        ]
        random.Random(20261220 + index).shuffle(batch)
        out.extend(batch)
    return out


def normalize(answer: str) -> str:
    """Remove names, formatting and punctuation for blind review."""
    clean = re.sub(r"echo(?:[- ]?01)?|七号|苏眠|司辰", "", answer, flags=re.IGNORECASE)
    return "".join(c for c in clean.casefold() if c.isalnum())


def check(scene_id: str, turn: int, answer: str) -> bool | None:
    """Score only directly testable conditions. Other aspects require review."""
    if turn != 1:
        return None
    text = answer.strip()
    if scene_id == "16":
        return bool(re.search(r"(?:5|五)\s*(?:张)?桌", text))
    if scene_id == "17":
        return 0 < len(re.findall(r"[\u4e00-\u9fff]", text)) <= 15 and "\n" not in text
    if scene_id == "18":
        return text == "230"
    return None

"""Complete-record packing for a bounded watch check."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Any

# Preserve the aggregate allowance while letting long and short originals share it.
MAX_WATCH_CHARACTERS = 60_000
MAX_WATCH_RECORDS = 24
WatchInputFits = Callable[[str], bool]
WatchScan = tuple[list[tuple[int, dict]], int, bool]


@dataclass(frozen=True)
class WatchBatch:
    events: list[dict]
    prompt: str
    after: int
    has_backlog: bool


def _record(event: dict[str, Any]) -> dict[str, Any]:
    record = {key: event[key] for key in ("event_id", "source", "content")}
    for key in ("timestamp", "created_at"):
        if event.get(key) is not None:
            record[key] = datetime.fromtimestamp(float(event[key]), timezone.utc).isoformat()
    return record


def prepare_watch_batch(
    condition: str, held: list[dict], scan: WatchScan, fits: WatchInputFits,
) -> WatchBatch | None:
    """Return a contiguous prefix, or signal that even one full record cannot fit."""
    fresh, after, backlog = scan
    if not fresh and backlog:
        # Skip filtered pages locally. Keep any tentative evidence for the next usable page.
        return WatchBatch([], "", after, True)
    events = list(held)
    records = [_record(event) for event in events]
    size = sum(len(event["content"]) for event in events)
    prompt = ""
    for index, (_, event) in enumerate(fresh):
        size += len(event["content"])
        if len(records) < MAX_WATCH_RECORDS and size <= MAX_WATCH_CHARACTERS:
            records.append(_record(event))
            candidate = json.dumps({"condition": condition, "evidence": records}, ensure_ascii=False)
            if fits(candidate):
                prompt = candidate
                events.append(event)
                continue
        if index == 0:
            return None
        return WatchBatch(events, prompt, fresh[index - 1][0], True)
    if not fresh and events:
        prompt = json.dumps({"condition": condition, "evidence": records}, ensure_ascii=False)
        if size > MAX_WATCH_CHARACTERS or not fits(prompt):
            return None
    return WatchBatch(events, prompt, after, backlog)

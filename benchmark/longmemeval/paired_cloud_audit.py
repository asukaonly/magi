"""Check each historical summary against its own links and the frozen case's L1 sources."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

PERIOD_SECONDS = {"hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}


def audit_historical_summaries(work: Path, cutoff: float, namespace: str) -> dict[str, dict[str, Any]]:
    memory = work / "data/data/memory"
    with closing(sqlite3.connect(f"{(memory / 'l1_events.db').as_uri()}?mode=ro", uri=True)) as l1:
        original_events = dict(
            l1.execute(
                "SELECT event_id,timestamp FROM fact_events WHERE user_id=? AND source='chat' AND deleted_at IS NULL",
                (namespace,),
            )
        )
    windows = {}
    with closing(sqlite3.connect(f"{(memory / 'memory.db').as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for period, seconds in PERIOD_SECONDS.items():
            start = cutoff - seconds
            window_events = {
                event for event, timestamp in original_events.items() if start <= timestamp <= cutoff
            }
            summaries = db.execute(
                """SELECT summary_id,period_start,period_end,source_event_ids,source_event_count
                   FROM summaries WHERE summary_type='temporal' AND summary_category=?
                      AND ABS(period_start-?) < 0.001 AND ABS(period_end-?) < 0.001 AND derivation_state='current'
                   ORDER BY summary_id""",
                (period, start, cutoff),
            ).fetchall()
            records = []
            for summary in summaries:
                linked = {
                    row[0]
                    for row in db.execute(
                        "SELECT event_id FROM summary_event_links WHERE summary_id=?", (summary["summary_id"],)
                    )
                }
                declared = set(json.loads(summary["source_event_ids"] or "[]"))
                matched = linked.intersection(original_events)
                records.append(
                    {
                        "summary_id": summary["summary_id"],
                        "period_start": summary["period_start"],
                        "period_end": summary["period_end"],
                        "link_count": len(linked),
                        "declared_source_count": summary["source_event_count"],
                        "same_namespace_event_ids": sorted(matched),
                        "same_namespace_links": len(matched),
                        "in_window_links": len(matched & window_events),
                        "prior_window_event_ids": sorted(e for e in matched if original_events[e] < start),
                        "future_event_ids": sorted(e for e in matched if original_events[e] > cutoff),
                        "unmatched_links": sorted(linked - matched),
                        "declared_only": sorted(declared - linked),
                        "linked_only": sorted(linked - declared),
                    }
                )
            if not records:
                state = "missing_with_sources" if window_events else "no_source_events"
            elif all(
                r["in_window_links"]
                and r["link_count"] == r["same_namespace_links"] == r["declared_source_count"]
                and not r["future_event_ids"]
                and not r["declared_only"]
                and not r["linked_only"]
                for r in records
            ):
                state = "linked"
            else:
                state = "source_mismatch"
            windows[period] = {
                "state": state,
                "expected_start": start,
                "expected_end": cutoff,
                "window_source_count": len(window_events),
                "summaries": records,
            }
    return windows

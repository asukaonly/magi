"""Discover bounded original references within one confirmed import."""

from __future__ import annotations

from ...core.sqlite import sqlite_connection_async


async def imported_words(
    path: str, job_id: str, *, start: float | None, end: float, limit: int
) -> tuple[list[str], bool] | None:
    """Never read archive bodies from the import ledger or hydrate another job."""
    async with sqlite_connection_async(path, profile="readonly") as db:
        await db.execute("BEGIN")
        job = await db.execute_fetchall(
            """SELECT status FROM history_import_jobs
               WHERE job_id=? AND status IN ('running','ready','completed')
                AND quick_ready=1 AND deleted_at IS NULL
                AND json_array_length(included_source_ids_json)>0
                AND json_array_length(self_participant_ids_json)>0""",
            (job_id,),
        )
        if not job:
            return None
        rows = await db.execute_fetchall(
            """SELECT source.event_id FROM history_import_job_records AS membership
               JOIN history_import_jobs AS job ON job.job_id=membership.job_id
               JOIN history_import_source_records AS source
                 ON source.source_record_key=membership.source_record_key
               WHERE membership.job_id=? AND membership.raw_state='stored'
                 AND source.speaker_role='user' AND source.source_role IN ('user','unknown')
                 AND source.source_id IN (SELECT value FROM json_each(job.included_source_ids_json))
                 AND source.speaker_id IN (SELECT value FROM json_each(job.self_participant_ids_json))
                 AND source.timestamp_confidence IN ('frontmatter','source_name','exact')
                 AND (? IS NULL OR source.event_at>=?) AND source.event_at<?
               ORDER BY source.event_at DESC,source.event_id LIMIT ?""",
            (job_id, start, start, end, limit + 1),
        )
    return [str(row[0]) for row in rows[:limit]], len(rows) > limit or job[0][0] != "completed"

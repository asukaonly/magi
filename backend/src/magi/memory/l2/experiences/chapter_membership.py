"""Maintain disjoint manual chapters across exclusion, restoration and withdrawal."""

from __future__ import annotations

from collections.abc import Iterable
import json

import aiosqlite


async def clear_missing_chapter_links(db: aiosqlite.Connection, key: str) -> None:
    """Never reconnect an exclusion to a different chapter reusing a removed ID."""
    await db.execute(
        """UPDATE experience_members SET excluded_chapter_id=NULL
           WHERE experience_id=? AND excluded_chapter_id IS NOT NULL AND excluded_chapter_id
           NOT IN (SELECT chapter_id FROM experience_chapters WHERE experience_id=?)""",
        (key, key),
    )


async def reconcile_chapters(
    db: aiosqlite.Connection, key: str, ordered_ids: Iterable[str], now: float
) -> None:
    """Keep surviving manual boundaries and consume saved links only on explicit restore."""
    active = {ref: index for index, ref in enumerate(ordered_ids)}
    returning = await db.execute_fetchall(
        """SELECT member_id, excluded_chapter_id FROM experience_members
           WHERE experience_id=? AND member_type='event' AND role!='excluded'
           AND excluded_chapter_id IS NOT NULL""",
        (key,),
    )
    by_chapter: dict[str, list[str]] = {}
    for ref, chapter in returning:
        by_chapter.setdefault(chapter, []).append(ref)
    chapters = await db.execute_fetchall(
        "SELECT chapter_id,event_ids_json FROM experience_chapters WHERE experience_id=?", (key,)
    )
    for chapter, encoded in chapters:
        previous = json.loads(encoded)
        retained = [ref for ref in previous if ref in active]
        if chapter in by_chapter:
            retained.extend(by_chapter[chapter])
            retained.sort(key=active.__getitem__)
        if not retained:
            await db.execute(
                "DELETE FROM experience_chapters WHERE experience_id=? AND chapter_id=?", (key, chapter)
            )
        elif retained != previous:
            await db.execute(
                """UPDATE experience_chapters SET event_ids_json=?,updated_at=?
                   WHERE experience_id=? AND chapter_id=?""",
                (json.dumps(retained), now, key, chapter),
            )
    if returning:
        await db.execute(
            """UPDATE experience_members SET excluded_chapter_id=NULL
               WHERE experience_id=? AND role!='excluded' AND excluded_chapter_id IS NOT NULL""",
            (key,),
        )
    await clear_missing_chapter_links(db, key)

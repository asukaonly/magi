"""Explicit SQLite composition for timeline integration tests."""

from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.source_event_projection import build_source_memory_event
from magi.core.sqlite_reads import share_sqlite_reads
from magi.memory.assets.sqlite_references import SqliteAssetReferenceRepository
from magi.memory.l3.daily_mood.store import DailyMoodAggregateStore
from magi.timeline.persistence.sqlite_cover import SqliteTimelineCoverRepository
from magi.timeline.service import TimelineService

from .db_schema import apply_chain_schema
from .source_event_payloads import make_source_event_payload


def build_timeline_service(memory, **kwargs):
    path = getattr(memory, "memory_db_path", None)
    if path:
        apply_chain_schema("memory_shared", path)
        kwargs.setdefault("read_batch", share_sqlite_reads)
        kwargs.setdefault("cover_repository", SqliteTimelineCoverRepository(db_path=str(path)))
        if not hasattr(memory, "asset_references"):
            memory.asset_references = SqliteAssetReferenceRepository(str(path))
        if not hasattr(memory, "daily_mood"):
            memory.daily_mood = DailyMoodAggregateStore(str(path))
    return TimelineService(memory, **kwargs)


async def add_timeline_event(
    store, key: str, *, owner: str = CANONICAL_LOCAL_USER, source: str = "external_activity",
    title: str = "Sample", content: str = "Event text", **output,
) -> None:
    payload = make_source_event_payload(
        owner_user_id=owner, idempotency_key=key,
        output_dict={
            "source_type": source, "source_item_id": key,
            "occurred_at": 1700, "captured_at": 1700, **output,
        },
        projection_dict={"title": title, "summary": content},
    )
    await store.l1.store(build_source_memory_event(payload, event_id=key))

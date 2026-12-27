"""On-demand personal review from current task states and verified watch results."""

import time
from typing import Literal

from pydantic import BaseModel, Field

from .models import ItemPage
from .watch_service import get_attention_watch_service

_REVIEW_LIMIT = 3
ReviewView = Literal["next", "waiting", "watches"]


class ReviewItem(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    version: int = Field(ge=1)


class ReviewChange(ReviewItem):
    summary: str = Field(min_length=1)


class PersonalReview(BaseModel):
    my_turn: list[ReviewItem] = Field(max_length=_REVIEW_LIMIT)
    waiting: list[ReviewItem] = Field(max_length=_REVIEW_LIMIT)
    changes: list[ReviewChange] = Field(max_length=_REVIEW_LIMIT)
    more: list[ReviewView]


def _links(page: ItemPage) -> list[ReviewItem]:
    return [ReviewItem(id=item.id, title=item.title, version=item.version) for item in page.items]


async def read_personal_review(user_id: str) -> PersonalReview:
    """Bound the review independently of full task or watch pagination."""
    watches = get_attention_watch_service()
    tasks = watches.tasks
    async with tasks.lock, watches.evidence.memory.memory_operation_guard():
        if tasks._clearing:
            raise RuntimeError("Personal review is unavailable during data clearing")
        actions = await tasks.store.query(user_id, view="next", limit=_REVIEW_LIMIT)
        waiting = await tasks.store.query(user_id, view="waiting", limit=_REVIEW_LIMIT)
        rows = await tasks.store.review_watch_rows(user_id, limit=_REVIEW_LIMIT + 1)
        more: list[ReviewView] = []
        if actions.next_offset is not None:
            more.append("next")
        if waiting.next_offset is not None:
            more.append("waiting")
        if len(rows) > _REVIEW_LIMIT:
            more.append("watches")
        changes = []
        for row in rows[:_REVIEW_LIMIT]:
            watch = await watches.validate_result(row)
            if watch.result and await watches.may_surface(user_id, watch, now=time.time()):
                changes.append(ReviewChange(
                    id=watch.id, title=watch.title, version=watch.version, summary=watch.result.summary,
                ))
        return PersonalReview(my_turn=_links(actions), waiting=_links(waiting), changes=changes, more=more)

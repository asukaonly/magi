"""Shared API composition for profile and chat edits."""

from typing import TYPE_CHECKING

from ...user_profile import (
    UserProfileCommandService,
    UserProfileQueryService,
)
from ...user_profile.portrait_projection_builder import UserPortraitProjectionBuilder
from ...user_profile.portrait_projection_repository import UserPortraitProjectionRepository
from ...user_profile.projection_builder import UserProfileProjectionBuilder
from ...user_profile.projection_repository import UserProfileProjectionRepository

if TYPE_CHECKING:
    from ...memory.unified_store import UnifiedMemoryStore


def build_profile_services(
    unified_memory: "UnifiedMemoryStore",
) -> tuple[UserProfileQueryService, UserProfileCommandService]:
    l2 = unified_memory.l2
    if l2 is None:
        raise RuntimeError("L2 store is not initialized")
    db_path = l2.db_path
    repository = UserProfileProjectionRepository(db_path)
    builder = UserProfileProjectionBuilder(l2)
    portrait_repository = UserPortraitProjectionRepository(db_path)
    portrait_builder = UserPortraitProjectionBuilder(l2)
    query_service = UserProfileQueryService(repository=repository, builder=builder)
    command_service = UserProfileCommandService(
        unified_memory=unified_memory,
        query_service=query_service,
        portrait_repository=portrait_repository,
        portrait_builder=portrait_builder,
    )
    return query_service, command_service

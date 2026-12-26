"""Resolve which surfaces an OutreachIntent should reach (deterministic)."""
from __future__ import annotations

from typing import Any, Callable

from magi_plugin_sdk.channels import ChannelTarget

from ..channels.private_access import is_owner_binding, owner_reference
from ..core.logger import get_logger
from .contracts import OutreachIntent, ResolvedTargets

logger = get_logger(__name__)


class TargetResolver:
    """A live mapping may confirm the original recipient, never add a new one."""

    def __init__(self, *, read_service_factory: Callable[[], Any], session_mapper: Any) -> None:
        self._read_service_factory = read_service_factory
        self._session_mapper = session_mapper

    async def resolve(self, intent: OutreachIntent) -> ResolvedTargets:
        session_id = intent.origin_session_id
        if not session_id:
            return ResolvedTargets()

        desktop_session_id: str | None = None
        try:
            summary = await self._read_service_factory().aget_session_summary(
                intent.user_id, session_id
            )
            if summary is not None:
                desktop_session_id = session_id
        except Exception:
            logger.warning("outreach: session validity check failed", exc_info=True)
            raise

        if desktop_session_id is None:
            return ResolvedTargets()

        if not intent.origin_owner_ref:
            return ResolvedTargets(desktop_session_id=desktop_session_id)

        mapping = await self._session_mapper.lookup_by_session(session_id)
        external = None
        if (is_owner_binding(mapping) and mapping.channel_type != "chat_sse"
                and mapping.magi_session_id == session_id and mapping.magi_user_id == intent.user_id
                and owner_reference(mapping) == intent.origin_owner_ref):
            external = ChannelTarget(
                channel_type=mapping.channel_type,
                external_chat_id=mapping.external_chat_id,
                external_thread_id=mapping.external_thread_id,
                magi_session_id=session_id, magi_user_id=intent.user_id,
            )

        return ResolvedTargets(desktop_session_id=desktop_session_id, external=external)

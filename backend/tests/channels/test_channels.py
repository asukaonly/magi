"""Tests for the channel abstraction layer."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.channel_identity import local_channel_resolver
from magi.channels.persistence.session_mappings import SqliteChannelSessionRepository
from magi.identity import CANONICAL_LOCAL_USER, ExternalIdentity

from _shared.sqlite_privacy import assert_sqlite_fragment_absent
from magi.channels.base import Channel
from magi.channels.contracts import (
    ChannelTarget,
    OutboundContent,
)
from magi.channels.registry import ChannelRegistry
from magi.channels.session_mapper import ChannelSessionMapper as _ChannelSessionMapper
from magi_plugin_sdk.delivery import DeliveryReceipt
from magi_plugin_sdk.channels import (
    ChannelInboundClearStrategy,
    ChannelInboundClearRequest,
    ChannelInboundContext,
    ChannelInboundRejectedError,
    ChannelProviderTimeEvidence,
)


class _AllowingBoundary:
    @asynccontextmanager
    async def operation(self, _context, **_kwargs):
        yield


_INBOUND_CONTEXT = ChannelInboundContext(
    channel_type="telegram",
    stream_id="account-1",
    admission_evidence=ChannelProviderTimeEvidence(provider_occurred_at_ms=1),
    clear_generation=0,
)


class ChannelSessionMapper(_ChannelSessionMapper):
    """Test adapter that supplies the mandatory host ingress context."""

    def __init__(self, **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(
            ingress_boundary=_AllowingBoundary(),  # type: ignore[arg-type]
            **kwargs,
        )

    async def resolve_or_create(
        self,
        *,
        inbound_context: ChannelInboundContext = _INBOUND_CONTEXT,
        **kwargs,
    ):
        return await super().resolve_or_create(
            inbound_context=inbound_context,
            **kwargs,
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class FakeChannel(Channel):
    """Minimal test-only channel implementation."""

    inbound_clear_strategy = ChannelInboundClearStrategy.PROVIDER_TIME

    def __init__(self, name: str = "fake") -> None:
        self._name = name
        self.started = False
        self.stopped = False

    @property
    def channel_type(self) -> str:
        return self._name

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        self.stopped = True

    async def deliver(self, target: ChannelTarget, content: OutboundContent) -> DeliveryReceipt:
        return DeliveryReceipt(target.channel_type, "native", 1, target.magi_session_id, content.delivery_id)

    async def send_typing_indicator(self, target: ChannelTarget) -> None:
        pass

    @asynccontextmanager
    async def inbound_clear_boundary(
        self,
        request: ChannelInboundClearRequest,
    ):
        del request
        yield


# ---------------------------------------------------------------------------
# ChannelRegistry
# ---------------------------------------------------------------------------

class TestChannelRegistry:

    def test_duplicate_register_raises(self) -> None:
        reg = ChannelRegistry()
        reg.register(FakeChannel("telegram"))
        with pytest.raises(ValueError, match="already registered"):
            reg.register(FakeChannel("telegram"))


    def test_register_rejects_channel_without_clear_strategy(self) -> None:
        reg = ChannelRegistry()
        channel = FakeChannel("undeclared")
        channel.inbound_clear_strategy = None
        with pytest.raises(ValueError, match="must declare"):
            reg.register(channel)

    def test_register_rejects_external_channel_without_clear_hook(self) -> None:
        class _MissingClearHookChannel(FakeChannel):
            inbound_clear_boundary = Channel.inbound_clear_boundary

        reg = ChannelRegistry()
        channel = _MissingClearHookChannel("external")
        with pytest.raises(ValueError, match="inbound_clear_boundary"):
            reg.register(channel)

    @pytest.mark.asyncio
    async def test_start_and_stop_all(self) -> None:
        reg = ChannelRegistry()
        ch1 = FakeChannel("a")
        ch2 = FakeChannel("b")
        reg.register(ch1)
        reg.register(ch2)
        assert reg.get("a") is ch1
        assert reg.get("b") is ch2
        await reg.start_all()
        assert ch1.started and ch2.started
        await reg.stop_all()
        assert ch1.stopped and ch2.stopped
        assert reg.get("a") is None
        assert reg.all_channels() == []

    @pytest.mark.asyncio
    async def test_excluded_channel_is_not_exposed_as_active(self) -> None:
        reg = ChannelRegistry()
        blocked = FakeChannel("blocked")
        healthy = FakeChannel("healthy")
        reg.register(blocked)
        reg.register(healthy)

        await reg.start_all(excluded_channel_types={"blocked"})

        assert blocked.started is False
        assert reg.get("blocked") is None
        assert reg.all_channels() == [healthy]
        assert healthy.started is True


# ---------------------------------------------------------------------------
# ChannelSessionMapper
# ---------------------------------------------------------------------------

@pytest.fixture
def resolver(runtime_paths_with_schema):
    return local_channel_resolver(runtime_paths_with_schema)


@pytest.fixture
def mapper_db(runtime_paths_with_schema) -> str:
    return str(runtime_paths_with_schema.channels_db_path)


@pytest.fixture
def session_provisioner():
    class _FakeSessionProvisioner:
        def __init__(self) -> None:
            self.created: list[dict[str, object]] = []
            self.available_session_ids: set[str] = set()

        async def create_channel_session(self, **kwargs):  # type: ignore[no-untyped-def]
            self.created.append(dict(kwargs))
            session_id = f"chsess_{len(self.created):012d}"
            self.available_session_ids.add(session_id)
            return session_id

        async def is_channel_session_available(
            self,
            *,
            magi_user_id: str,
            session_id: str,
        ) -> bool:
            del magi_user_id
            return session_id in self.available_session_ids

    return _FakeSessionProvisioner()


@pytest.mark.asyncio
class TestChannelSessionMapper:
    async def test_resolve_creates_new_session(
        self, mapper_db: str, session_provisioner, resolver
    ) -> None:
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()

        mapping = await mapper.resolve_or_create(
            channel_type="telegram",
            external_chat_id="12345",
            external_user_id="user1",
            is_group=False,
            display_name="TG: @testuser",
        )

        assert mapping.channel_type == "telegram"
        assert mapping.external_chat_id == "12345"
        assert mapping.magi_session_id.startswith("chsess_")
        assert not mapping.is_group
        assert mapping.magi_user_id == "local_user"
        assert len(session_provisioner.created) == 1
        assert session_provisioner.created[0]["display_name"] == "TG: @testuser"

    async def test_resolve_canonicalizes_user_id_via_resolver(
        self, mapper_db: str, session_provisioner, resolver
    ) -> None:
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()

        mapping = await mapper.resolve_or_create(
            channel_type="weixin",
            external_chat_id="o9cq805VkoHSU8CcaDYe0iaJa-DM@im.wechat",
            external_user_id="o9cq805VkoHSU8CcaDYe0iaJa-DM@im.wechat",
        )

        assert mapping.magi_user_id == CANONICAL_LOCAL_USER
        assert await resolver.lookup_externals(CANONICAL_LOCAL_USER) == [
            ExternalIdentity(channel_type="weixin", external_user_id=mapping.external_chat_id)
        ]
        assert (
            mapping.external_chat_id
            == "o9cq805VkoHSU8CcaDYe0iaJa-DM@im.wechat"
        )

    @pytest.mark.parametrize("new_owner", ["owner-b", "", None])
    async def test_existing_session_requires_current_canonical_owner(
        self, mapper_db, session_provisioner, new_owner,
    ) -> None:
        resolver = SimpleNamespace(resolve=AsyncMock(side_effect=["owner-a", new_owner]))
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()
        request = dict(channel_type="telegram", external_chat_id="chat", external_user_id="sender")
        original = await mapper.resolve_or_create(**request)
        assert original.magi_user_id == "owner-a"
        with pytest.raises(ChannelInboundRejectedError):
            await mapper.resolve_or_create(**request)
        assert await mapper.lookup("telegram", "chat") == original
        assert len(session_provisioner.created) == 1
        assert resolver.resolve.await_count == 2

    async def test_resolve_returns_existing(
        self, mapper_db: str, session_provisioner, resolver
    ) -> None:
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()

        first = await mapper.resolve_or_create(
            channel_type="telegram",
            external_chat_id="12345",
            external_user_id="user1",
        )
        second = await mapper.resolve_or_create(
            channel_type="telegram",
            external_chat_id="12345",
            external_user_id="user1",
        )

        assert first.magi_session_id == second.magi_session_id
        # Session provisioner called only once (first create)
        assert len(session_provisioner.created) == 1

    async def test_resolve_replaces_mapping_to_deleted_chat(
        self, mapper_db: str, session_provisioner, resolver
    ) -> None:
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()
        first = await mapper.resolve_or_create(
            channel_type="telegram",
            external_chat_id="12345",
            external_user_id="user1",
        )
        session_provisioner.available_session_ids.remove(first.magi_session_id)

        replacement = await mapper.resolve_or_create(
            channel_type="telegram",
            external_chat_id="12345",
            external_user_id="user1",
        )

        assert replacement.magi_session_id != first.magi_session_id
        assert await mapper.lookup_by_session(first.magi_session_id) is None
        assert len(session_provisioner.created) == 2

    async def test_concurrent_resolve_creates_one_session(
        self, mapper_db: str, session_provisioner, resolver
    ) -> None:
        import asyncio

        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()

        first, second = await asyncio.gather(
            mapper.resolve_or_create(
                channel_type="telegram",
                external_chat_id="12345",
                external_user_id="user1",
            ),
            mapper.resolve_or_create(
                channel_type="telegram",
                external_chat_id="12345",
                external_user_id="user1",
            ),
        )

        assert first.magi_session_id == second.magi_session_id
        assert len(session_provisioner.created) == 1

    async def test_clear_conversation_state_preserves_channel_preferences(
        self, mapper_db: str, session_provisioner, resolver
    ) -> None:
        import aiosqlite

        private_marker = "magi-channel-private-marker-that-must-not-survive"
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()
        await mapper.resolve_or_create(
            channel_type="telegram",
            external_chat_id="12345",
            external_user_id="user1",
        )
        async with aiosqlite.connect(mapper_db) as database:
            await database.execute(
                """
                INSERT INTO channel_binding_settings(
                    channel_type, external_user_id, auto_approve, updated_at_ms
                ) VALUES ('telegram', 'user1', 1, 1)
                """
            )
            await database.execute(
                """
                INSERT INTO outreach_outbox(
                    correlation_id, channel_scope, intent_fingerprint,
                    intent_json, release_at_ms, status, created_at_ms
                ) VALUES ('task-1', 'telegram', 'fingerprint', ?, 1, 'pending', 1)
                """,
                (private_marker,),
            )
            await database.commit()

        counts = await mapper.clear_conversation_state()

        assert counts["channel_session_mappings"] == 1
        assert counts["outreach_outbox"] == 1
        assert await mapper.lookup("telegram", "12345") is None
        async with aiosqlite.connect(mapper_db) as database:
            assert await (
                await database.execute(
                    "SELECT COUNT(*) FROM channel_binding_settings"
                )
            ).fetchone() == (1,)
        assert_sqlite_fragment_absent(mapper_db, private_marker)


    async def test_mapping_and_cursor_operations_are_isolated_by_channel_and_chat(
        self, mapper_db, session_provisioner, resolver
    ):
        mapper = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await mapper.initialize()
        assert await mapper.lookup("telegram", "shared") is None
        keys = [("telegram", "shared", True), ("telegram", "other", False), ("weixin", "shared", False)]
        saved = []
        for channel, chat, is_group in keys:
            mapping = await mapper.resolve_or_create(
                channel_type=channel,
                external_chat_id=chat,
                external_user_id="external-user",
                is_group=is_group,
                display_name=f"{channel}/{chat}",
            )
            saved.append(mapping)
            assert await mapper.lookup(channel, chat) == mapping
            assert await mapper.lookup_by_session(mapping.magi_session_id) == mapping
            assert mapping.is_group is is_group
            assert session_provisioner.created[-1]["display_name"] == f"{channel}/{chat}"
            assert await mapper.get_notification_cursor(channel, chat) == 0
        assert len({row.magi_session_id for row in saved}) == 3
        for cursor, (channel, chat, _) in zip([10, 20, 30], keys, strict=True):
            await mapper.update_notification_cursor(channel, chat, cursor)
        await mapper.update_notification_cursor("telegram", "shared", 42)
        reopened = ChannelSessionMapper(
            repository=SqliteChannelSessionRepository(mapper_db),
            session_provisioner=session_provisioner,
            identity_resolver=resolver,
        )
        await reopened.initialize()
        assert [await reopened.get_notification_cursor(channel, chat) for channel, chat, _ in keys] == [
            42,
            20,
            30,
        ]
        await reopened.delete_mapping("telegram", "shared")
        assert await reopened.lookup("telegram", "shared") is None
        assert await reopened.lookup_by_session(saved[0].magi_session_id) is None
        for mapping in saved[1:]:
            assert await reopened.lookup(mapping.channel_type, mapping.external_chat_id) == mapping
            assert await reopened.lookup_by_session(mapping.magi_session_id) == mapping
        assert {row.magi_session_id for row in await reopened.list_all()} == {
            row.magi_session_id for row in saved[1:]
        }
        assert len(session_provisioner.created) == 3


@pytest.mark.asyncio
async def test_threads_and_connections_have_independent_sessions(mapper_db, session_provisioner, resolver):
    mapper = ChannelSessionMapper(
        repository=SqliteChannelSessionRepository(mapper_db),
        session_provisioner=session_provisioner,
        identity_resolver=resolver,
    )
    await mapper.initialize()
    async def resolve(connection, thread):
        return await mapper.resolve_or_create(
            channel_type=connection, external_chat_id="shared-chat", external_user_id="u",
            external_thread_id=thread,
        )
    root = await resolve("connection-a:telegram", None)
    first = await resolve("connection-a:telegram", "topic-1")
    second = await resolve("connection-a:telegram", "topic-2")
    other = await resolve("connection-b:telegram", "topic-1")
    assert len({x.magi_session_id for x in (root, first, second, other)}) == 4
    assert (await resolve("connection-a:telegram", "topic-1")).magi_session_id == first.magi_session_id
    assert (await mapper.lookup_by_session(first.magi_session_id)).external_thread_id == "topic-1"
    await mapper.delete_mapping("connection-a:telegram", "shared-chat", external_thread_id="topic-1")
    assert await mapper.lookup("connection-a:telegram", "shared-chat", external_thread_id="topic-1") is None
    assert (await mapper.lookup("connection-a:telegram", "shared-chat", external_thread_id="topic-2")).magi_session_id == second.magi_session_id
    assert (await mapper.lookup("connection-a:telegram", "shared-chat")).magi_session_id == root.magi_session_id
    assert (await mapper.lookup("connection-b:telegram", "shared-chat", external_thread_id="topic-1")).magi_session_id == other.magi_session_id

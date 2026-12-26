import pytest
from types import SimpleNamespace
from magi.outreach.contracts import OutreachIntent, OutreachKind
from magi.outreach.target_resolver import TargetResolver
from .owner import approve, mapping, owner_reference


def _intent(session_id="s1"):
    return OutreachIntent(
        kind=OutreachKind.TASK_COMPLETED, user_id="local_user", origin_session_id=session_id, origin_owner_ref=owner_reference(mapping()),
        title="t", facts="f", correlation_id="c1", completed_at_ms=1,
    )


class _ReadService:
    def __init__(self, exists: bool, *, fail: bool = False):
        self._exists = exists
        self._fail = fail

    async def aget_session_summary(self, user_id, session_id):
        if self._fail:
            raise OSError("chat database unavailable")
        return SimpleNamespace(session_id=session_id) if self._exists else None


class _Mapper:
    def __init__(self, mapping, *, fail: bool = False):
        self._mapping = mapping
        self._fail = fail

    async def lookup_by_session(self, magi_session_id):
        if self._fail:
            raise OSError("channel database unavailable")
        return self._mapping


@pytest.fixture(autouse=True)
def verified_owner(monkeypatch):
    return approve(monkeypatch)


@pytest.mark.asyncio
async def test_external_origin_yields_desktop_and_external():
    r = TargetResolver(read_service_factory=lambda: _ReadService(True),
                       session_mapper=_Mapper(mapping("telegram")))
    out = await r.resolve(_intent())
    assert out.desktop_session_id == "s1"
    assert out.external is not None and out.external.channel_type == "telegram"
    assert out.external.external_chat_id == "X1" and out.external.magi_session_id == "s1"
    assert out.external.external_thread_id == "thread"



@pytest.mark.asyncio
async def test_desktop_origin_yields_desktop_only():
    r = TargetResolver(read_service_factory=lambda: _ReadService(True),
                       session_mapper=_Mapper(mapping("chat_sse")))
    out = await r.resolve(_intent())
    assert out.desktop_session_id == "s1"
    assert out.external is None


@pytest.mark.asyncio
async def test_deleted_session_skips_all_outreach_targets():
    r = TargetResolver(read_service_factory=lambda: _ReadService(False),
                       session_mapper=_Mapper(mapping("telegram")))
    out = await r.resolve(_intent())
    assert out.desktop_session_id is None
    assert out.external is None


@pytest.mark.asyncio
async def test_failed_session_check_remains_retryable():
    r = TargetResolver(
        read_service_factory=lambda: _ReadService(False, fail=True),
        session_mapper=_Mapper(mapping("telegram")),
    )
    with pytest.raises(OSError, match="chat database unavailable"):
        await r.resolve(_intent())


@pytest.mark.asyncio
async def test_failed_session_mapping_check_remains_retryable():
    r = TargetResolver(
        read_service_factory=lambda: _ReadService(True),
        session_mapper=_Mapper(None, fail=True),
    )
    with pytest.raises(OSError, match="channel database unavailable"):
        await r.resolve(_intent())


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["no_origin", "session", "user", "sender", "chat", "thread", "group", "revoke"])
async def test_live_mapping_cannot_add_or_change_original_recipient(change, verified_owner):
    from dataclasses import replace

    intent = _intent()
    row = mapping()
    if change == "no_origin":
        intent = replace(intent, origin_owner_ref=None)
    elif change == "session":
        row.magi_session_id = "s2"
    elif change == "user":
        row.magi_user_id = "other"
    elif change == "sender":
        row = mapping(sender="second")
    elif change == "chat":
        row.external_chat_id = "new"
    elif change == "thread":
        row.external_thread_id = "new"
    elif change == "group":
        row.is_group = True
    else:
        verified_owner.agent.memory.owner_channel_refs = []
    resolver = TargetResolver(read_service_factory=lambda: _ReadService(True), session_mapper=_Mapper(row))
    targets = await resolver.resolve(intent)
    assert targets.desktop_session_id == "s1" and targets.external is None

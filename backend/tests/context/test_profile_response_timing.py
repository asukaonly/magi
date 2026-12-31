"""A communication fact retains its whole condition under the same evidence checks."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.context.user_profile_service import UserProfileService
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use


@pytest.mark.asyncio
async def test_scoped_profile_keeps_authorized_communication_conditions_until_withdrawal(monkeypatch):
    choice = "聊到家里的烦心事,先陪我吐槽,等我问再给建议"
    row = dict(
        assertion_id="a", entity_type="user", entity_id="user:u", trait_family="communication_profile",
        trait_name="communication.response_style.preferred", trait_value=choice, confidence_score=0.95,
        source_domain="user_authored", inference_depth="explicit", validation_state="stable",
        status="stable", temporal_scope="stable", user_feedback="confirmed", evidence_events=["event"],
    )
    other = dict(row, assertion_id="b", trait_name="communication.address.disallowed", trait_value='["老师"]')
    reader = AsyncMock(return_value=[row, other])
    monkeypatch.setattr("magi.context.user_profile_service.authorized_assertions", reader)
    memory = SimpleNamespace(l2=SimpleNamespace(), l1=SimpleNamespace(mutation_version=0))
    service = UserProfileService(unified_memory=memory)
    private = UseContext.capture(
        owner_id="u", sender_ref="u", persona_id="p", purpose="chat", visibility_scope=OWNER_PRIVATE,
    )
    with bind_use(private):
        first = await service.get_portrait_prompt_summary("u")
        assert choice in str(first) and "老师" in str(first)
        copy = await service.get_portrait_prompt_summary("u")
        copy.clear()
        assert await service.get_portrait_prompt_summary("u") == first
        name = await service.get_display_name("u")
        prefs = await service.get_preference_summary("u")
        name = "" if name == "unknown" else name
        await service.verify_prompt("u", name, prefs, first)
        reader.assert_awaited_once()
        reader.return_value = [other]
        memory.l1.mutation_version += 1
        with pytest.raises(RuntimeError, match="evidence changed"):
            await service.verify_prompt("u", name, prefs, first)
        assert choice not in str(await service.get_portrait_prompt_summary("u"))
    with bind_use(replace(private, sender_ref="visitor")):
        assert await service.get_portrait_prompt_summary("u") == []

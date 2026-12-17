"""The host classifies sensitive traits by ontology root, independent of value."""

import pytest

from magi.memory.l2.profile_protection import is_private_trait, requires_profile_confirmation


@pytest.mark.parametrize(
    "trait",
    [
        "identity.real_name",
        "identity.location.home",
        "identity.birth_date",
        "medical.condition",
        "relationship.family",
        "health.diagnosis",
        "religion",
    ],
)
def test_private_trait_requires_confirmation(trait):
    assert is_private_trait(trait)
    assert requires_profile_confirmation(trait)


def test_non_private_communication_choice_requires_confirmation_when_inferred():
    assert not is_private_trait("communication.address.preferred")
    assert requires_profile_confirmation("communication.response_style.preferred")
    assert not requires_profile_confirmation("interest.attention")


@pytest.mark.parametrize(
    "trait, value",
    [
        ("identity.real_name", "Ivy"),
        ("communication.address.preferred", "Ivy"),
        ("communication.response_style.preferred", "先给结论"),
    ],
)
async def test_repetition_is_not_consent_but_manual_confirmation_survives_retraction(
    l2_store_with_schema,
    trait,
    value,
):
    from magi.user_profile.portrait_projection_builder import UserPortraitProjectionBuilder
    from magi.user_profile.projection_builder import UserProfileProjectionBuilder
    from memory.l2.test_chat_directives import _candidate

    store = l2_store_with_schema
    ids = [f"mention-{index}" for index in range(5)]
    for event_id in ids:
        assertion_id = await store.upsert_assertion_candidate(
            _candidate("suggest", event_id, value, trait)
        )

    async def prompt():
        profile = await UserProfileProjectionBuilder(store).build()
        portrait = await UserPortraitProjectionBuilder(store, profile_projection=profile).build()
        return " ".join(portrait.prompt_summary)

    before = await store.get_tom_assertion(assertion_id=assertion_id)
    assert before["status"] == "tentative"
    assert not (await UserProfileProjectionBuilder(store).build()).display_name
    assert value not in await prompt()
    await store.apply_user_feedback(assertion_id=assertion_id, feedback="confirmed")
    assert value in await prompt()
    await store.forget_source_events(ids, reason="user_delete_event")
    assert value in await prompt()


async def test_prohibited_real_name_cannot_become_the_fallback_display_name(l2_store_with_schema):
    from magi.user_profile.projection_builder import UserProfileProjectionBuilder
    from memory.l2.test_chat_directives import _candidate

    store = l2_store_with_schema
    real = await store.upsert_assertion_candidate(
        _candidate("suggest", "e1", "X", "identity.real_name")
    )
    await store.apply_user_feedback(assertion_id=real, feedback="confirmed")
    await store.upsert_assertion_candidate(
        _candidate("stop", "e2", "X", "communication.address.disallowed")
    )
    profile = await UserProfileProjectionBuilder(store).build()
    assert profile.real_name == "X"
    assert not profile.display_name

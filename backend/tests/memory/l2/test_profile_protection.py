"""The host classifies sensitive traits by ontology root, independent of value."""

import pytest

from magi.memory.l2.profile_protection import is_private_trait, requires_profile_confirmation


@pytest.mark.parametrize("trait", [
    "identity.real_name", "identity.location.home", "identity.birth_date",
    "medical.condition", "relationship.family", "health.diagnosis", "religion",
])
def test_private_trait_requires_confirmation(trait):
    assert is_private_trait(trait)
    assert requires_profile_confirmation(trait)


def test_non_private_communication_choice_requires_confirmation_when_inferred():
    assert not is_private_trait("communication.address.preferred")
    assert requires_profile_confirmation("communication.response_style.preferred")
    assert not requires_profile_confirmation("interest.attention")

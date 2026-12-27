"""Model generation has no authority to opt a draft into freeform mode."""

from unittest.mock import Mock

import pytest

from magi.api.routers.personality_config_schemas import PersonalityConfigModel
from magi.api.services.personality_generation.normalization import normalize_generated_personality_payload
from magi.api.services.personality_generation.pipeline import generate_personality_config_result


def _payload():
    return {"name": "Someone", "identity_core": {"prompt_mode": "freeform", "identity_statement": "Hello"}}


def test_model_output_cannot_skip_structured_validation():
    with pytest.raises(ValueError, match="structured authoring"):
        normalize_generated_personality_payload(_payload(), require_minimum=True)


@pytest.mark.asyncio
async def test_raw_prompt_does_not_reach_generation_providers():
    resolver = Mock()
    with pytest.raises(ValueError, match="cannot be regenerated"):
        await generate_personality_config_result(
            "rewrite", current_config=PersonalityConfigModel.model_validate(_payload()), adapter_resolver=resolver,
        )
    resolver.assert_not_called()

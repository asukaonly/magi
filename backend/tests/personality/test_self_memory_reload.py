from __future__ import annotations

import pytest

from magi.personality.loader import PersonalityConfig
from magi.personality.self_memory import SelfMemory


def _config(name: str) -> PersonalityConfig:
    return PersonalityConfig.from_dict(
        {
            "name": name,
            "identity_core": {"identity_statement": f"{name} identity."},
        }
    )


@pytest.mark.asyncio
async def test_reload_personality_restores_previous_fields_when_loading_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous_config = _config("Previous")
    memory = SelfMemory(
        "previous_persona",
        enable_evolution=False,
        personality_config=previous_config,
    )

    async def fail_load() -> None:
        raise RuntimeError("personality load failed")

    monkeypatch.setattr(memory, "_load_personality", fail_load)

    with pytest.raises(RuntimeError, match="personality load failed"):
        await memory.reload_personality("target_persona")

    assert memory.personality_name == "previous_persona"
    assert memory._personality_config is previous_config


@pytest.mark.asyncio
async def test_reload_personality_keeps_success_when_milestone_recording_fails() -> None:
    previous_config = _config("Previous")
    target_config = _config("Target")
    memory = SelfMemory(
        "previous_persona",
        enable_evolution=True,
        personality_config=previous_config,
    )

    class _FailingGrowthEngine:
        async def record_milestone(self, **kwargs) -> None:
            _ = kwargs
            raise RuntimeError("milestone write failed")

    memory._growth_engine = _FailingGrowthEngine()

    await memory.reload_personality(
        "target_persona",
        personality_config=target_config,
    )

    assert memory.personality_name == "target_persona"
    assert memory._personality_config is target_config


@pytest.mark.asyncio
async def test_reload_personality_syncs_persona_id_and_resets_sub_engine_caches() -> None:
    previous_config = _config("Previous")
    target_config = _config("Target")
    memory = SelfMemory(
        "previous_persona",
        enable_evolution=True,
        persona_id="persona-old",
        personality_config=previous_config,
    )

    class _FakeSessionStateEngine:
        persona_id = "persona-old"

    class _FakeGrowthEngine:
        persona_id = "persona-old"
        _relationship_cache = {"u1": object()}
        _milestone_cache = [object()]
        recorded: list[tuple[str, str]] = []

        async def record_milestone(self, **kwargs) -> None:
            self.recorded.append((self.persona_id, str(kwargs.get("title", ""))))

    session_state = _FakeSessionStateEngine()
    growth = _FakeGrowthEngine()
    memory._session_state_engine = session_state
    memory._growth_engine = growth

    await memory.reload_personality(
        "target_persona",
        personality_config=target_config,
        persona_id="persona-new",
    )

    assert memory.persona_id == "persona-new"
    assert session_state.persona_id == "persona-new"
    assert growth.persona_id == "persona-new"
    assert growth._relationship_cache == {}
    assert growth._milestone_cache is None
    assert growth.recorded == [("persona-new", "Personality switched to Target")]


@pytest.mark.asyncio
async def test_reload_personality_replaces_real_engines_without_mutating_old_owners(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    ensure_db_schema,
) -> None:
    from magi.utils.runtime import RuntimePaths

    paths = RuntimePaths(base_dir=tmp_path)
    ensure_db_schema("emotional", paths.emotional_db_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)

    memory = SelfMemory(
        "previous_persona",
        enable_evolution=True,
        persona_id="persona-old",
        personality_config=_config("Previous"),
    )
    await memory.init()
    old_session_engine = memory._session_state_engine
    old_growth_engine = memory._growth_engine
    assert old_session_engine is not None
    assert old_growth_engine is not None

    await memory.reload_personality(
        "target_persona",
        personality_config=_config("Target"),
        persona_id="persona-new",
    )

    assert memory.persona_id == "persona-new"
    assert memory._session_state_engine is not old_session_engine
    assert memory._growth_engine is not old_growth_engine
    assert old_session_engine.persona_id == "persona-old"
    assert old_growth_engine.persona_id == "persona-old"
    assert memory._session_state_engine is not None and memory._session_state_engine.persona_id == "persona-new"
    assert memory._growth_engine is not None and memory._growth_engine.persona_id == "persona-new"


@pytest.mark.asyncio
async def test_reload_personality_restores_persona_id_when_loading_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous_config = _config("Previous")
    memory = SelfMemory(
        "previous_persona",
        enable_evolution=False,
        persona_id="persona-old",
        personality_config=previous_config,
    )

    async def fail_load() -> None:
        raise RuntimeError("personality load failed")

    monkeypatch.setattr(memory, "_load_personality", fail_load)

    with pytest.raises(RuntimeError, match="personality load failed"):
        await memory.reload_personality("target_persona", persona_id="persona-new")

    assert memory.personality_name == "previous_persona"
    assert memory.persona_id == "persona-old"
    assert memory._personality_config is previous_config

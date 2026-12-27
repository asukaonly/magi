"""Tests for personality schema and JSON loader."""

import json
from pathlib import Path

import pytest

from magi.api.routers.personality_config import PersonalityConfigModel, _build_diffs
from magi.personality.loader import PersonalityConfig, PersonalityLoader


def test_json_loader_reads_personality_file(tmp_path):
    payload = {
        "name": "Kai",
        "description": "Calm operator persona.",
        "avatar": "portrait.png",
        "appearance_prompt": "portrait prompt",
        "identity_core": {
            "identity_statement": "A long background.",
            "attention_biases": ["risk", "clarity"],
        },
        "idiolect": {
            "sentence_style": "Calm",
        },
        "situational_shifts": [
            {
                "when": "User in danger",
                "shift": "Immediate care mode",
                "serious_clamp": True,
            }
        ],
        "closeness_growth": {
            "familiar": "More relaxed.",
            "close": "Direct and loyal.",
            "turning_point": "",
        },
    }
    validated = PersonalityConfigModel.model_validate(payload)
    (tmp_path / "kai.json").write_text(validated.model_dump_json(), encoding="utf-8")

    loader = PersonalityLoader(str(tmp_path))
    config = loader.load("kai")
    assert config.name == "Kai"
    assert config.situational_shifts[0].shift == "Immediate care mode"
    assert config.situational_shifts[0].serious_clamp is True
    assert config.closeness_growth.familiar == "More relaxed."
    assert loader.list_available() == ["kai"]

    assert config.to_dict() == validated.model_dump()


def test_freeform_config_round_trips_unicode_and_editor_scaffolding(tmp_path):
    statement = "  我 叫 Kai。\r\n\n\t  * 🍃  \n"
    statement += "🍃" * (12_000 - len(statement))
    config = {
        "name": "Kai", "avatar": "kai.png", "description": "Profile", "appearance_prompt": "Portrait",
        "identity_core": {"prompt_mode": "freeform", "identity_statement": statement},
        "registers": {name: {} for name in ("chat", "analysis", "task", "emotional", "crisis")},
    }
    model = PersonalityConfigModel.model_validate(config)
    (tmp_path / "kai.json").write_text(model.model_dump_json(), encoding="utf-8")
    loaded = PersonalityLoader(str(tmp_path)).load("kai")
    assert loaded.identity_core.identity_statement == statement
    assert loaded.identity_core.prompt_mode == "freeform"
    assert loaded.identity_core.to_dict() == model.identity_core.model_dump()
    assert loaded.to_dict() == model.model_dump()
    assert loaded.registers.keys() == config["registers"].keys()
    assert loaded.bootstrap is None


@pytest.mark.parametrize("extra", [
    {"identity_core": {"values_loved": ["hidden"]}},
    {"identity_core": {"values_rejected": ["hidden"]}},
    {"identity_core": {"attention_biases": ["hidden"]}},
    {"idiolect": {"sentence_style": "hidden"}},
    {"idiolect": {"chattiness": 0.6}},
    {"registers": {"chat": {"examples": ["hidden"]}}},
    {"registers": {"task": {"behavior": "hidden"}}},
    {"registers": {"unknown": {}}},
    {"closeness_growth": {"turning_point": "hidden"}},
    {"situational_shifts": [{"serious_clamp": True}]},
    {"interim_lines": {"thinking": ["hidden"]}},
    {"bootstrap": {}},
])
def test_freeform_config_rejects_hidden_structured_fields(extra):
    payload = {
        "name": "Kai", **extra,
        "identity_core": {
            "prompt_mode": "freeform", "identity_statement": "Text", **extra.get("identity_core", {}),
        },
    }
    with pytest.raises(ValueError):
        PersonalityConfigModel.model_validate(payload)
    with pytest.raises(ValueError):
        PersonalityConfig.from_dict(payload)


def test_personality_diffs_preserve_changed_values_and_exclude_unchanged_fields():
    left = PersonalityConfigModel(
        identity_core={"identity_statement": "Original identity", "values_loved": ["clarity"]}
    ).model_dump()
    right = PersonalityConfigModel.model_validate(left).model_dump()
    right["identity_core"]["identity_statement"] = "A different core."
    assert [diff.model_dump() for diff in _build_diffs(left, right)] == [
        {
            "field": "identity_core.identity_statement",
            "field_label": "Identity Statement",
            "old_value": "Original identity",
            "new_value": "A different core.",
        }
    ]
    assert _build_diffs(left, left) == []
    assert left["identity_core"]["identity_statement"] == "Original identity"


def test_builtin_personalities_load_validate_and_render_required_registers():
    from magi.context.renderer import PromptContextRenderer
    from magi.personality.turn_planner import PersonaTurnPlanner

    preset_root = Path(__file__).resolve().parents[2] / "personalities"
    files = sorted((preset_root / "en").glob("*.json")) + sorted(
        (preset_root / "zh").glob("*.json")
    )
    assert files
    scenarios = [
        ("chat", "hello", "chat"),
        ("analysis", "look at this design", "analysis"),
        ("task", "do this work", "task"),
        ("emotional", "I feel sad", "chat"),
        ("crisis", "emergency", "chat"),
    ]
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        validated = PersonalityConfigModel.model_validate(payload)
        config = PersonalityLoader(str(path.parent)).load(path.stem)
        assert config.name == validated.name, path.name
        assert "prompt_mode" not in validated.model_dump()["identity_core"]
        assert config.identity_core.to_dict() == config.to_dict()["identity_core"] == payload["identity_core"]
        for register, message, scenario in scenarios:
            definition = validated.registers[register]
            assert definition.description and definition.behavior, (path.name, register)
            plan = PersonaTurnPlanner().build_plan(
                config=config, user_message=message, scenario=scenario, task_category="chat"
            )
            # Some presets prefer their optional casual register for ordinary chat.
            selected = "casual" if register == "chat" and "casual" in config.registers else register
            assert plan.register == selected, (path.name, register)
            assert plan.register_behavior == config.registers[selected].behavior
            rendered = "\n".join(PromptContextRenderer()._render_persona_turn_steer(plan))
            assert plan.register_behavior in rendered, (path.name, register)
            if register == "crisis":
                assert plan.register_is_hard_clamp and plan.persona_intensity == 0

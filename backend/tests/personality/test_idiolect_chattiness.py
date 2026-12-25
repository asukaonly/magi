from __future__ import annotations

import json
from pathlib import Path

import pytest


from magi.personality.loader import PersonalityConfig


@pytest.mark.parametrize("extra, expected", [({"chattiness": 0.8}, 0.8), ({}, 0.5)])
def test_personality_config_parses_optional_chattiness(extra, expected):
    cfg = PersonalityConfig.from_dict({"name": "T", "idiolect": {"sentence_style": "x", **extra}})
    assert cfg.idiolect.chattiness == expected


_PRESETS = Path(__file__).resolve().parents[2] / "personalities"


@pytest.mark.parametrize("locale,suffix", [("zh", ""), ("en", "_en")])
def test_shipped_voice_has_a_consistent_pace_per_persona(locale, suffix):
    for name, expected in {"xiaoman": 0.45, "chichi": 0.6, "sichen_studio": 0.35, "qihao": 0.55}.items():
        raw = json.loads((_PRESETS / locale / f"{name}{suffix}.json").read_text())
        assert PersonalityConfig.from_dict(raw).idiolect.chattiness == expected

"""Personality loader for JSON payload files."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from magi_plugin_sdk.runtime_paths import get_magi_home
from typing import Any, Dict, List, Literal, Optional

from .authoring import validate_prompt_mode

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Schema dataclasses
# ---------------------------------------------------------------------------


def _public_fields(fields: list[tuple[str, Any]]) -> dict[str, Any]:
    """Keep structured snapshots stable and omit the registry's alternate views."""
    return {
        key: value for key, value in fields
        if key != "translations" and not (key == "prompt_mode" and value is None)
    }


@dataclass
class IdentityCore:
    """Who the persona is at their core — stable across every turn."""

    identity_statement: str = ""
    """One-paragraph narrative identity: background, worldview, drives."""

    values_loved: List[str] = field(default_factory=list)
    """Things they genuinely care about (max ~5)."""

    values_rejected: List[str] = field(default_factory=list)
    """Things they push back on or refuse to perform (max ~5)."""

    attention_biases: List[str] = field(default_factory=list)
    """What they notice first in a conversation (max ~5)."""

    prompt_mode: Literal["freeform"] | None = None
    """A freeform statement is the entire authored instruction, preserved verbatim."""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self, dict_factory=_public_fields)


@dataclass
class Idiolect:
    """Stable language fingerprint — consistent across all registers."""

    sentence_style: str = ""
    """Rhythm, length, and structure description."""

    vocab_available: List[str] = field(default_factory=list)
    """Signature words or phrases this persona uses."""

    vocab_avoided: List[str] = field(default_factory=list)
    """Words or patterns they would never use."""

    structural_quirks: List[str] = field(default_factory=list)
    """E.g. "drops subject pronouns", "never uses bullet lists in casual chat"."""

    chattiness: float = 0.5
    """Baseline conversational verbosity (0=terse, 1=chatty). Drives rhythm pacing."""


@dataclass
class Register:
    """One situational communication mode."""

    description: str = ""
    """Short label / intent for this register."""

    behavior: str = ""
    """How the persona responds when this register is active."""

    examples: List[str] = field(default_factory=list)
    """Few-shot blocks formatted as ``[User: ...]`` followed by a newline and reply."""


@dataclass
class SituationalShift:
    """One situational behavior shift or seriousness clamp."""

    when: str = ""
    """Natural-language condition describing when this shift applies."""

    shift: str = ""
    """How the persona responds or converges when this condition matches."""

    serious_clamp: bool = False
    """True when this condition requires lowering playfulness / clamping persona intensity."""


@dataclass
class ClosenessGrowth:
    """Optional relationship-depth expression guidance (system-managed stages)."""

    familiar: str = ""
    """How the persona relaxes once familiar with the user."""

    close: str = ""
    """How the persona opens up when truly close (requires turning_point if defined)."""

    turning_point: str = ""
    """Optional relational turning point condition evaluated in post-turn understanding."""


@dataclass
class BootstrapConfig:
    style_instruction: str = ""
    opening_line: str = ""
    max_rounds: int = 3

    opening_examples: List[str] = field(default_factory=list)
    """Optional author-curated first-contact voice anchors (few-shot).

    When empty, the opening prompt falls back to the persona's ``chat``
    register examples.
    """


# ---------------------------------------------------------------------------
# Top-level config
# ---------------------------------------------------------------------------


@dataclass
class PersonalityConfig:
    """Complete personality configuration loaded from a JSON preset file."""

    name: str = "AI Assistant"
    avatar: str = ""
    description: str = ""
    appearance_prompt: str = ""

    identity_core: IdentityCore = field(default_factory=IdentityCore)
    idiolect: Idiolect = field(default_factory=Idiolect)

    registers: Dict[str, Register] = field(default_factory=dict)
    """Keyed by register name: "chat", "analysis", "task", "emotional", "crisis"."""

    situational_shifts: List[SituationalShift] = field(default_factory=list)
    """Context-triggered shifts and seriousness clamps."""

    closeness_growth: ClosenessGrowth = field(default_factory=ClosenessGrowth)
    """Optional guidance for familiar and close relationship stages."""

    interim_lines: Dict[str, List[str]] = field(default_factory=dict)
    """Interim placeholder lines while orchestration or explore tasks run."""

    bootstrap: Optional[BootstrapConfig] = None

    # Only populated by the registry. Never accept translations from an editor
    # or preview, or publish them as part of an individual configuration.
    translations: dict[str, PersonalityConfig] = field(default_factory=dict, init=False, repr=False)

    @property
    def growth_source(self) -> PersonalityConfig:
        """Select the same authored basis for durable decisions regardless of install order."""
        return self.for_locale("zh")

    def for_locale(self, locale: str) -> PersonalityConfig:
        """Return one authored presentation without changing the stored source."""
        return self.translations.get(locale, self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PersonalityConfig":
        validate_prompt_mode(data)
        ic_raw = data.get("identity_core") or {}
        il_raw = data.get("idiolect") or {}

        return cls(
            name=str(data.get("name", "AI Assistant")),
            avatar=str(data.get("avatar", "")),
            description=str(data.get("description", "")),
            appearance_prompt=str(data.get("appearance_prompt", "")),
            identity_core=_parse_identity_core(ic_raw),
            idiolect=_parse_idiolect(il_raw),
            registers=_parse_registers(data.get("registers") or {}),
            situational_shifts=_parse_situational_shifts(data.get("situational_shifts") or []),
            closeness_growth=_parse_closeness_growth(data.get("closeness_growth")),
            interim_lines=_parse_interim_lines(data.get("interim_lines") or {}),
            bootstrap=_parse_bootstrap(data.get("bootstrap")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self, dict_factory=_public_fields)


def _parse_identity_core(raw: Dict[str, Any]) -> IdentityCore:
    return IdentityCore(
        identity_statement=str(raw.get("identity_statement", "")),
        prompt_mode=raw.get("prompt_mode"),
        values_loved=[str(v) for v in raw.get("values_loved", [])],
        values_rejected=[str(v) for v in raw.get("values_rejected", [])],
        attention_biases=[str(v) for v in raw.get("attention_biases", [])],
    )


def _parse_idiolect(raw: Dict[str, Any]) -> Idiolect:
    return Idiolect(
        sentence_style=str(raw.get("sentence_style", "")),
        vocab_available=[str(v) for v in raw.get("vocab_available", [])],
        vocab_avoided=[str(v) for v in raw.get("vocab_avoided", [])],
        structural_quirks=[str(v) for v in raw.get("structural_quirks", [])],
        chattiness=float(raw.get("chattiness", 0.5)),
    )


def _parse_registers(raw: Dict[str, Any]) -> Dict[str, Register]:
    registers: Dict[str, Register] = {}
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        registers[key] = Register(
            description=str(val.get("description", "")),
            behavior=str(val.get("behavior", "")),
            examples=[str(e) for e in val.get("examples", []) if isinstance(e, str)],
        )
    return registers


def _parse_situational_shifts(raw: List[Any]) -> List[SituationalShift]:
    shifts: List[SituationalShift] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        shifts.append(
            SituationalShift(
                when=str(item.get("when", "")),
                shift=str(item.get("shift", "")),
                serious_clamp=bool(item.get("serious_clamp", False)),
            )
        )
    return shifts


def _parse_closeness_growth(raw: Any) -> ClosenessGrowth:
    if not isinstance(raw, dict):
        return ClosenessGrowth()
    return ClosenessGrowth(
        familiar=str(raw.get("familiar", "")),
        close=str(raw.get("close", "")),
        turning_point=str(raw.get("turning_point", "")),
    )


def _parse_bootstrap(raw: Any) -> Optional[BootstrapConfig]:
    if not isinstance(raw, dict):
        return None
    return BootstrapConfig(
        style_instruction=str(raw.get("style_instruction", "")),
        opening_line=str(raw.get("opening_line", "")),
        max_rounds=int(raw.get("max_rounds", 3)),
        opening_examples=[str(e) for e in raw.get("opening_examples", []) if isinstance(e, str)],
    )


def _parse_interim_lines(raw: Dict[str, Any]) -> Dict[str, List[str]]:
    interim: Dict[str, List[str]] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            continue
        lines = _parse_interim_line_value(value)
        if lines:
            interim[key] = lines
    return interim


def _parse_interim_line_value(value: Any) -> List[str]:
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


class PersonalityLoader:
    """Load personality configuration files."""

    def __init__(self, personalities_path: str = "./personalities"):
        self.personalities_path = Path(personalities_path)
        self._cache: Dict[str, PersonalityConfig] = {}

    def _resolve_file_path(self, name: str) -> Path:
        direct_path = self.personalities_path / f"{name}.json"
        if direct_path.exists():
            return direct_path

        alternatives = [
            get_magi_home() / "personalities" / f"{name}.json",
            Path(f"./personalities/{name}.json"),
            Path(__file__).resolve().parents[3] / "personalities" / f"{name}.json",
            Path(f"./backend/personalities/{name}.json"),
        ]
        for alt in alternatives:
            if alt.exists():
                return alt
        raise FileNotFoundError(f"Personality file not found: {name}.json")

    def load(self, name: str) -> PersonalityConfig:
        if name in self._cache:
            return self._cache[name]
        file_path = self._resolve_file_path(name)

        content = file_path.read_text(encoding="utf-8")
        try:
            data = json.loads(content)
            if not isinstance(data, dict):
                raise ValueError("Personality payload must be a JSON object")
            # Strip top-level "meta" wrapper when the file has exactly that shape.
            if "meta" in data:
                data = {k: v for k, v in data.items() if k != "meta"}
            config = PersonalityConfig.from_dict(data)
        except Exception as exc:
            logger.warning(
                "Failed to parse personality file %s: %s, using defaults", file_path, exc
            )
            config = PersonalityConfig()
        self._cache[name] = config
        return config

    def load_raw(self, name: str) -> str:
        try:
            file_path = self._resolve_file_path(name)
        except FileNotFoundError:
            return ""
        try:
            return file_path.read_text(encoding="utf-8")
        except Exception:
            return ""

    def reload(self, name: str) -> PersonalityConfig:
        self._cache.pop(name, None)
        return self.load(name)

    def clear_cache(self, name: Optional[str] = None) -> None:
        if name:
            self._cache.pop(name, None)
        else:
            self._cache.clear()

    def list_available(self) -> List[str]:
        if not self.personalities_path.exists():
            return []
        return sorted(path.stem for path in self.personalities_path.glob("*.json"))


__all__ = [
    "IdentityCore",
    "Idiolect",
    "Register",
    "SituationalShift",
    "ClosenessGrowth",
    "BootstrapConfig",
    "PersonalityConfig",
    "PersonalityLoader",
]

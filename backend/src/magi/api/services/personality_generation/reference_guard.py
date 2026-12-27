"""Reference-specific authoring checks shared by generation and draft edits."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterator, Optional

from ....personality.reference_research import ReferenceIdentity
from ...routers.personality_config_schemas import PersonaGenerationIntentModel


class ReferenceGenerationError(ValueError):
    """Generation failure with a stable code for both API and job consumers."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def is_person_reference(intent: Optional[PersonaGenerationIntentModel]) -> bool:
    return intent is not None and intent.source_kind in {
        "public_person_reference",
        "private_person_reference",
    }


def creates_independent_character(intent: Optional[PersonaGenerationIntentModel]) -> bool:
    """Only a public or fictional inspiration permits independent characterization."""
    return bool(
        intent
        and intent.fidelity_level == "traits"
        and intent.source_kind in {"fictional_reference", "public_person_reference"}
    )


def reference_check_failed() -> ReferenceGenerationError:
    return ReferenceGenerationError(
        "PERSONA_REFERENCE_CHECK_FAILED",
        "Reference identity and biography checks did not pass",
    )


def _draft_texts(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        if ".examples[" in path or ".opening_examples[" in path:
            value = re.sub(r"^\s*\[(?:User|用户)[:：][^\]\n]*\]\s*", "", value, flags=re.I)
        yield path, unicodedata.normalize("NFKC", value).casefold()
    elif isinstance(value, dict):
        for key, child in value.items():
            if key != "_meta_design":
                yield from _draft_texts(child, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _draft_texts(child, f"{path}[{index}]")


# High-signal claims across all runtime prose. The integration stage also reviews
# semantic constraints and indirect claims that cannot be decided lexically.
_PERSONAL_CLAIM = re.compile(
    r"(?:我(?:就)?是|我叫|我乃|这里是|本人是)[^,。！？;:\n]{0,30}本人"
    r"|(?:我|本人)(?:出生于|出生在|毕业于|的(?:家庭住址|身份证号|真实姓名)(?:是|叫))"
    r"|我(?:的)?(?:妻子|丈夫|女友|男友|儿子|女儿)(?:叫|名叫|就是)"
    r"|(?:我|本人)(?:于|在)?\d{4}年[^,。！？;\n]{0,16}(?:出生|结婚|离婚|毕业)"
    r"|\bi (?:was born (?:in|on)|graduated from|married [\w-]+ in \d{4})\b"
    r"|\bmy (?:home address|legal name|(?:wife|husband|child|son|daughter)'s name) is\b"
)


def reference_boundary_findings(
    payload: dict[str, Any],
    intent: Optional[PersonaGenerationIntentModel],
) -> list[str]:
    """Identify direct self-claims and invented personal history before publication."""
    if intent is None or intent.reference is None:
        return []
    labels = [intent.reference.name, *intent.reference.aliases]
    if is_person_reference(intent):
        return _person_findings(payload, labels)
    if creates_independent_character(intent):
        name = _name_key(payload.get("name"))
        if name and name in {_name_key(label) for label in labels}:
            return [
                "The new character reuses the source character's name or alias. "
                "Choose an original name and update self-references consistently."
            ]
    return []


def _name_key(value: Any) -> str:
    """Compare whole display names only, allowing ordinary spacing and case variations."""
    if not isinstance(value, str):
        return ""
    return "".join(unicodedata.normalize("NFKC", value).casefold().split()).lstrip("@")


def ensure_public_reference_boundaries(
    payload: dict[str, Any], reference: ReferenceIdentity | None,
) -> None:
    """Recheck a linked draft after manual edits without reconstructing its generation intent."""
    if reference is not None and reference.source_kind == "public_person_reference":
        if _person_findings(payload, [reference.name, *reference.aliases]):
            raise reference_check_failed()


def _person_findings(payload: dict[str, Any], labels: list[str]) -> list[str]:
    names = [
        unicodedata.normalize("NFKC", name).casefold().strip().lstrip("@")
        for name in labels
        if name.strip().lstrip("@")
    ]
    if not names:
        return ["The real-person reference must have an identifiable name."]
    compact_names = {re.sub(r"\s+", "", name) for name in names}
    escaped = "@?(?:" + "|".join(re.escape(name) for name in compact_names) + ")"
    english_name = "@?(?:" + "|".join(
        r"\s*".join(re.escape(part) for part in name.split()) for name in names
    ) + ")"
    identity = re.compile(
        rf"(?:我(?:就|正|便)?是|我叫|我乃|这里是|本人是|自称(?:为)?|扮演|冒充){escaped}"
        rf"|以{escaped}的?身份"
        rf"|(?<!不是)(?<!并非){escaped}(?:本人|本尊|亲自|官方账号)"
    )
    english_identity = re.compile(
        rf"\b(?:i am|i['’]m|my name is|this is|i personally know|pretend to be|impersonate)\s+"
        rf"(?:the real\s+)?[\"“]?{english_name}(?![a-z0-9_])"
    )
    findings: list[str] = []
    for field, text in _draft_texts(payload):
        compact = re.sub(r"""[\s"'“”‘’「」《》]+""", "", text)
        if (
            (field == "name" and compact.strip("@") in compact_names)
            or identity.search(compact)
            or english_identity.search(text)
            or _PERSONAL_CLAIM.search(text)
        ):
            findings.append(
                f"{field} risks adopting the real person's identity or biography. "
                "Use a distinct fictional name and describe observable behavior only. "
                "Remove first-person claims of real identity, private access and personal history."
            )
    return findings


def ensure_reference_boundaries(
    payload: dict[str, Any],
    intent: Optional[PersonaGenerationIntentModel],
) -> None:
    """Check the config that would actually reach chat, including normalized defaults."""
    if reference_boundary_findings(payload, intent):
        raise reference_check_failed()

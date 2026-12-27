"""Only explicit alternate spellings can connect a source to a selected subject."""

from __future__ import annotations

from magi.personality.reference_research.anchors import subject_in_text
from magi.personality.reference_research.models import ReferenceIdentity


def test_native_name_and_work_spelling_require_confirmed_equivalents() -> None:
    candidate = ReferenceIdentity(
        source_kind="fictional_reference",
        name="后藤一里",
        work_title="孤独摇滚！",
    )
    body = "「ぼっち・ざ・ろっく！」 後藤 ひとりの紹介"
    assert not subject_in_text(candidate, body, require_scope=True)
    candidate.aliases = ["後藤ひとり"]
    assert subject_in_text(candidate, body, require_scope=False)
    assert not subject_in_text(candidate, body, require_scope=True)
    candidate.work_aliases = ["ぼっち・ざ・ろっく!"]
    assert subject_in_text(candidate, body, require_scope=True)
    candidate.version = "劇場総集編"
    assert not subject_in_text(candidate, body, require_scope=True)
    assert subject_in_text(candidate, "劇場総集編 " + body, require_scope=True)


def test_account_and_latin_name_must_not_match_an_unrelated_longer_word() -> None:
    person = ReferenceIdentity(
        source_kind="public_person_reference",
        name="晴",
        aliases=["Sun"],
        context="Photo blog @blue.sky",
    )
    assert subject_in_text(person, "Interview with ＳＵＮ (@Blue.Sky).", require_scope=True)
    for page in ("Sunny @blue.sky", "Sun @blue.sky2", "Sun @blue.sky.us", "Sun @red.sky", "Sun"):
        assert not subject_in_text(person, page, require_scope=True)


def test_public_clues_bind_accounts_without_exposing_contact_in_search() -> None:
    from magi.personality.reference_research.identity import (
        build_reference_fingerprint,
        identity_matches,
        public_identity,
    )

    original = ReferenceIdentity(
        source_kind="public_person_reference",
        name="晴",
        context="合川 @blue.sky",
    )
    other = original.model_copy(update={"context": "合川 @blue.sky2"})
    assert not identity_matches(original, other)
    assert build_reference_fingerprint(other) != build_reference_fingerprint(original)
    assert identity_matches(
        original, original.model_copy(update={"context": "合川 @blue.sky，摄影作者"})
    )
    assert not identity_matches(original, original.model_copy(update={"context": "上海 @blue.sky"}))
    assert not identity_matches(original, original.model_copy(update={"aliases": ["Another Sun"]}))
    assert not identity_matches(original, original.model_copy(update={"name": "Sun"}))
    private = original.model_copy(
        update={
            "context": "合川 @blue.sky，电话 12345678910，发给我 abc@example.com，https://private.test",
        }
    )
    assert public_identity(private)["context"] == "合川 @blue.sky"


def test_echo_may_omit_alias_keys_but_cannot_supply_alternate_names() -> None:
    from magi.personality.reference_research.identity import identity_matches

    selected = ReferenceIdentity(
        source_kind="fictional_reference",
        name="晴",
        aliases=["Sun"],
        work_aliases=["Summer"],
    )
    echo = ReferenceIdentity(source_kind="fictional_reference", name="晴")
    assert identity_matches(selected, echo)
    assert not identity_matches(selected, echo.model_copy(update={"aliases": ["Sky"]}))
    assert not identity_matches(selected, echo.model_copy(update={"work_aliases": ["Autumn"]}))

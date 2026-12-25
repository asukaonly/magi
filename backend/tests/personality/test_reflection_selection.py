"""Exercise local interpretation selection independently of provider generation."""

from magi.personality.reflection_models import PersonaReflection
from magi.personality.reflection_selection import ReflectionCandidate, ReflectionMatch
from magi.personality.reflection_situation import ReflectionHints, ReflectionSituation


def candidate(topic="concert", *, content="The balcony is quiet.", scope="choosing a venue",
              quote="violin", kind="perspective", identity="1"):
    thought = PersonaReflection(
        id=identity, persona_id="p", created_at=2, status="active", topic=topic, kind=kind,
        content=content, applicability=scope, citations=[{"event_id": "u", "quote": quote}],
    )
    return ReflectionCandidate(thought, (quote,))


def situation(text):
    return ReflectionSituation.prepare(text, ReflectionHints())


def test_only_directly_cited_user_excerpts_are_evidence():
    thought = candidate().thought
    thought.citations.append(thought.citations[0].model_copy(update={"event_id": "a", "quote": "orchid"}))
    item = ReflectionCandidate.from_validated(thought, {
        "u": {"author_type": "user", "content": "violin trees"},
        "a": {"author_type": "assistant", "content": "orchid"},
        "other": {"author_type": "user", "content": "drum"},
    })
    assert item.user_quotes == ("violin",)
    cues = situation("concert violin trees orchid drum venue balcony")
    match = ReflectionMatch.compare(item, cues)
    assert match.topic == {"concert"}
    assert match.scope == {"venue"}
    assert match.perspective == {"balcony"}
    assert match.evidence == {"violin"}


def test_empty_scope_and_partial_english_words_do_not_supply_anchors():
    item = candidate(topic="cartwheel", scope=" high ")
    assert not item.scope
    match = ReflectionMatch.compare(item, situation("High art"))
    assert not match.scope and not match.topic


def test_lexical_match_keeps_a_short_chinese_subject_inside_a_phrase():
    match = ReflectionMatch.compare(candidate(topic="古典吉他", quote="修理吉他"), situation("吉他"))
    assert match.topic == match.evidence == {"吉他"}

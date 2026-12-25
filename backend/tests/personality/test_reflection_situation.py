"""Check turn-local journal hints independently of L0 activation."""

from magi.memory.l0.contracts import AttentionExchange
from magi.personality.reflection_situation import ReflectionHints, ReflectionSituation


def test_continuation_keeps_only_latest_user_and_tracks_mentions_separately():
    recent = (
        AttentionExchange("t2", "The kettle stopped working", "Maybe the wiring"),
        AttentionExchange("t1", "My bicycle", "What about that saddle?"),
    )
    hints = ReflectionHints(exchanges=recent)
    cues = ReflectionSituation.prepare("It leaks now.", hints)
    assert "kettle" in cues.previous
    assert "bicycle" not in cues.previous
    assert {"wiring", "saddle"} <= cues.mentioned
    assert not {"wiring", "saddle"} & (cues.current | cues.previous | cues.supported)
    for text in ("By the way, it is raining", "A boy gave his cat a biscuit.", "…", "换个话题，他回来了"):
        assert not ReflectionSituation.prepare(text, hints).previous


def test_chinese_ellipsis_is_distinct_from_a_new_scene_with_a_pronoun():
    hints = ReflectionHints(exchanges=(AttentionExchange("t", "电饭煲刚修好", "清理了电路板"),))
    assert "电饭煲" in ReflectionSituation.prepare("我在等它重新启动。", hints).previous
    assert not ReflectionSituation.prepare("公交车站有个小孩，抱着他的小狗。", hints).previous


def test_only_direct_active_session_attention_and_connected_user_quotes_support_a_cue():
    good = dict(kind="focus", evidence_mode="direct", status="active", summary="garden plants")
    frames = [
        {"session": dict(user_id=uid, session_id=sid), "attention_items": [dict(good, summary="garden secret")]}
        for uid, sid in [("other", "s"), ("u", "wrong")]
    ]
    frames.append({
        "session": dict(user_id="u", session_id="s"),
        "attention_items": [good, dict(good, evidence_mode="inferred", summary="garden soccer"),
                            dict(good, status="background", summary="garden guess"),
                            dict(good, kind="constraint", summary="garden prohibition")],
    })
    hints = ReflectionHints.from_turn(
        user_id="u", session_id="s", exchanges=(), workbench=frames, associated=("garden seeds", "unrelated"),
    )
    assert ReflectionSituation.prepare("garden", hints).supported == {"garden", "plant", "seed"}
    assert not ReflectionSituation.prepare("university", hints).supported
    assert not ReflectionSituation.prepare("nothing", hints).supported


def test_short_identifiers_and_non_latin_scripts_can_still_supply_local_cues():
    for text, cue in [("DB timeout", "db"), ("VR", "vr"), ("моя гитара", "гитара"),
                      ("한국어 대화", "한국어"), ("موسيقى", "موسيقى")]:
        assert cue in ReflectionSituation.prepare(text, ReflectionHints()).current
    assert not ReflectionSituation.prepare("I am", ReflectionHints()).current
    assert not ReflectionSituation.prepare("我也是", ReflectionHints()).current


def test_a_compound_split_into_two_unigrams_survives_other_terms():
    from magi.personality.reflection_situation import _local_terms

    terms = _local_terms("琴友今天迟到", {"琴", "友", "迟到"})
    assert terms == {"琴友", "迟到"}
    assert _local_terms("琴，友", {"琴", "友"}) == set()

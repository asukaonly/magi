"""Exercise local interpretation selection independently of provider generation."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from magi.config import embedding_coordination
from magi.memory.embedding.embedding_service import EmbeddingProfile, MemoryEmbeddingService
from magi.memory.l0.contracts import AttentionExchange
from magi.personality.persona_journal_service import PersonaJournalService
from magi.personality.reflection_models import PersonaReflection
from magi.personality.reflection_selection import ReflectionCandidate, ReflectionMatch, Similarity, select_reflections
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


def test_low_signal_and_common_words_do_not_choose_an_episode():
    item = candidate("山顶日出", content="我觉得一个人也可以看日出。", quote="之前一个人去过")
    for text in ("我觉得还是一个人。", "今天又搞砸了。", "…"):
        assert not select_reflections([item], situation(text), {"1": Similarity(.49, .35, .4)}).selected


def test_focus_follows_a_pronoun_but_not_an_assistant_guess():
    right = candidate("风筝", quote="风筝没挂住", content="有意思的是线缠住了。")
    wrong = candidate("降落伞", quote="昨天下雨了", identity="2")
    hints = ReflectionHints(exchanges=(AttentionExchange("t1", "我把风筝拿出来了", "要带降落伞吗"),))
    cues = ReflectionSituation.prepare("它又挂住了。", hints)
    result = select_reflections([wrong, right], cues, {"1": Similarity(.35), "2": Similarity(.49)})
    assert result.selected == (right.thought,)
    assert result.decisions[1].route == "continuation"


def test_previous_subject_cannot_activate_unrelated_messages_or_rescue_a_partial_quote():
    prior = AttentionExchange("t1", "The kettle stopped working.", "Maybe the wiring")
    hints = ReflectionHints(exchanges=(prior,))
    old = candidate("kettle", content="Check the leak first.")
    for query in ("It is raining.", "By the way, it is raining.", "He found a leak in his roof.", "…"):
        assert not select_reflections([old], ReflectionSituation.prepare(query, hints), {}).selected
    cut = candidate(topic="kettle", quote="小周没替我接话")
    assert not select_reflections([cut], ReflectionSituation.prepare("快帮我接一句", hints), {}).selected


def test_continuation_requires_current_support_for_the_same_candidate():
    hints = ReflectionHints(exchanges=(AttentionExchange("t", "The kettle stopped working", "Maybe the wiring"),))
    old = candidate("kettle", content="Check the leak first.")
    bare = ReflectionSituation.prepare("Leak?", hints)
    assert not select_reflections([old], situation("Leak?"), {}).selected
    assert select_reflections([old], bare, {}).selected == (old.thought,)
    question = ReflectionSituation.prepare("Water underneath?", hints)
    assert not select_reflections([old], question, {}).selected
    assert select_reflections([old], question, {"1": Similarity(.38)}).selected == (old.thought,)
    unrelated = candidate("wiring")
    assert not select_reflections([unrelated], question, {"1": Similarity(.38)}).selected
    chinese = ReflectionHints(exchanges=(AttentionExchange("t", "电饭煲刚修好", "清理了电路板"),))
    rice = candidate("电饭煲", content="电源要检查。")
    assert select_reflections([rice], ReflectionSituation.prepare("电源？", chinese), {}).selected
    for query in ("公交车站有个小孩，抱着他的小狗。", "换个话题，他回来了。", "她在广州工作。"):
        assert not select_reflections([rice], ReflectionSituation.prepare(query, chinese), {}).selected


def test_new_subject_displaces_continuation_and_repeated_topic_does_not_fill_second_slot():
    old = candidate("music", quote="record")
    current = candidate("tickets", quote="tickets", identity="2")
    duplicate = candidate("tickets", quote="tickets", identity="3")
    hints = ReflectionHints(exchanges=(AttentionExchange("t1", "music", "record"),))
    cues = ReflectionSituation.prepare("But where are my tickets?", hints)
    result = select_reflections([old, current, duplicate], cues, {})
    assert result.selected == (current.thought,)


def test_separate_current_subjects_can_use_two_slots():
    items = [candidate(topic, identity=str(i)) for i, topic in enumerate(("train", "hotel", "ship"))]
    result = select_reflections(items, situation("train and hotel and ship"), {})
    assert result.selected == tuple(item.thought for item in items[:2])


def test_transfer_needs_a_situation_and_a_view_not_just_a_close_vector():
    cues = situation("My roommates quietly left me space to finish talking")
    for kind in ("self_review", "perspective", "open_question"):
        item = candidate("debate", kind=kind, scope="When a friend needs time to speak")
        selected = select_reflections([item], cues, {"1": Similarity(.51, .23, .63)})
        assert bool(selected.selected) == (kind != "open_question")
        assert not select_reflections([item], cues, {"1": Similarity(.51, .23, .25)}).selected


async def test_only_local_documents_split_fields_and_caches_stay_profile_scoped():
    engine = SimpleNamespace(
        embed_text=AsyncMock(return_value=SimpleNamespace(vector=[1., 0.])),
        embed_local_query=AsyncMock(return_value=SimpleNamespace(vector=[1., 0.])),
        embed_local_documents=AsyncMock(return_value=[
            SimpleNamespace(vector=v) for v in ([1., 0.], [0., 1.], [1., 0.])
        ]),
        embed_texts=AsyncMock(return_value=[SimpleNamespace(vector=[0., 1.])]),
        get_active_profile=AsyncMock(return_value=SimpleNamespace(profile_id="a", identity_kind="local")),
    )
    journal = PersonaJournalService(
        store=None, evidence=None, embedding_service=engine,
        personas=None, allow_events=None,
    )
    item = candidate(quote="private excerpt")
    scores = await journal._compute_semantic_scores("music", [item])
    assert scores["1"] == Similarity(1., 0., 1.)
    await journal._compute_semantic_scores("another", [item])
    engine.embed_text.assert_not_awaited()
    assert engine.embed_local_query.await_count == 2
    engine.embed_local_documents.assert_awaited_once_with([item.thought.content, "concert", item.scope])
    engine.get_active_profile.return_value = SimpleNamespace(profile_id="b", identity_kind="remote")
    scores = await journal._compute_semantic_scores("music", [item])
    assert scores["1"] == Similarity(0.)
    engine.embed_texts.assert_awaited_once_with([f"concert\n{item.scope}\n{item.thought.content}"])
    assert "private excerpt" not in repr(engine.embed_text.await_args_list)
    engine.get_active_profile.return_value = SimpleNamespace(profile_id="c", identity_kind="local")
    engine.embed_local_documents.return_value = []
    assert not await journal._compute_semantic_scores("broken", [item])
    assert engine.embed_texts.await_count == 1


async def test_profile_change_during_encoding_discards_scores_and_never_falls_back_to_remote(monkeypatch):
    engine = MemoryEmbeddingService(None)
    profile = EmbeddingProfile("a", "local", "test", 2, "v", identity_kind="local")
    monkeypatch.setattr(engine, "get_active_profile", AsyncMock(return_value=profile))
    monkeypatch.setattr(engine, "_is_local_mode", lambda: True)
    remote = AsyncMock(side_effect=AssertionError("Unexpected remote encoding"))
    monkeypatch.setattr(engine, "_embed_text_remote", remote)

    async def change_profile(texts):
        embedding_coordination._advance_embedding_execution_generation()
        return [[1., 0.] for _ in texts]

    manager = SimpleNamespace(
        model_name="test", model_identity="local-test", is_loaded=True,
        embed_history_query=AsyncMock(return_value=[1., 0.]), embed_batch=AsyncMock(side_effect=change_profile),
    )
    monkeypatch.setattr(engine, "_get_local_manager", lambda: manager)
    monkeypatch.setattr(embedding_coordination, "_EMBEDDING_EXECUTION_GENERATION", 0)
    journal = PersonaJournalService(store=None, evidence=None, personas=None, allow_events=None, embedding_service=engine)
    assert not await journal._compute_semantic_scores("private query", [candidate()])
    manager.embed_batch.assert_awaited_once()
    assert not journal._reflection_embedding_cache

    # The inspected local profile is stale when the query would be transmitted.
    monkeypatch.setattr(engine, "_is_local_mode", lambda: False)
    assert not await journal._compute_semantic_scores("private query", [candidate()])
    assert not await journal._compute_semantic_scores("private query", [candidate()], local_only=True)
    remote.assert_not_awaited()


def test_decision_preserves_admission_after_dedup_and_debug_counts_have_no_content():
    result = select_reflections(
        [candidate(identity="secret-a"), candidate(identity="secret-b"), candidate("garden", identity="secret-c")],
        situation("concert"), {},
    )
    assert result.decisions[0].support == ("topic",)
    assert result.decisions[1].admitted_by == "current_subject"
    assert result.decisions[1].reason == "no_added_focus"
    assert result.decisions[2].reason == "insufficient_support"
    assert result.diagnostic_counts() == {
        "eligible": 3, "selected": 1, "selected_episode": 1, "without_vector": 3,
        "skipped_no_added_focus": 1, "skipped_insufficient_support": 1,
    }


def test_decisions_distinguish_analogy_and_omitted_context():
    item = candidate()
    result = select_reflections([item], situation("new melody"), {"1": Similarity(.53, .31, .61)})
    assert result.decisions[0].route == "analogy"
    assert result.decisions[0].reason == "applicability_and_view"
    assert result.diagnostic_counts()["selected_analogy"] == 1
    empty = select_reflections([item], situation("…"), {})
    assert empty.diagnostic_counts()["skipped_no_content"] == 1
    assert select_reflections([], situation("concert"), {}).diagnostic_counts() == {"eligible": 0, "selected": 0}


def test_explicit_current_topic_precedes_a_better_scoring_older_subject():
    hints = ReflectionHints(exchanges=(AttentionExchange("t1", "Music festival", "Interesting"),))
    cues = ReflectionSituation.prepare("But where are my tickets?", hints)
    old = candidate("music", quote="music")
    current = candidate("tickets", quote="tickets", identity="2")
    result = select_reflections([old, current], cues, {
        "1": Similarity(.58, .42, .47), "2": Similarity(.41, .56, .20),
    })
    assert result.selected == (current.thought,)


def test_shared_referent_prefers_what_the_thought_is_about_over_a_passing_mention():
    hints = ReflectionHints(exchanges=(AttentionExchange("t1", "Morgan waited for me", "Morgan saw"),))
    cues = ReflectionSituation.prepare("That moment meant so much", hints)
    aside = candidate("games", quote="Morgan played well")
    focus = candidate("trusting Morgan", quote="I felt relief", identity="2")
    result = select_reflections([aside, focus], cues, {
        "1": Similarity(.38, .32, .47), "2": Similarity(.34, .31, .32),
    })
    assert result.selected == (focus.thought,)


def test_same_word_in_application_and_view_is_not_independent_support():
    item = candidate("留点时间", content="卡住也没关系。", scope="卡住时等人说完", quote="慢慢讲")
    for query, scores in [
        ("电脑卡住了。", Similarity(.57, .38, .51)),
        ("我今天没卡住，大家很快就把会开完了。", Similarity(.67, .41, .48)),
        ("机器卡住了。", Similarity(.83)),
        ("卡住了。", Similarity()),
        ("跟姐姐说搬家的事，电话卡住了，等了半天才接通。", Similarity(.66, .48, .62)),
    ]:
        result = select_reflections([item], situation(query), {"1": scores})
        assert not result.selected
        assert result.decisions[0].reason in {"single_repeated_cue", "partial_situation"}
    for query, scores in [
        ("今天演讲的时候，我又卡住了。", Similarity(.60, .47, .60)),
        ("我说着说着卡住了，她就等我慢慢说完。", Similarity()),
    ]:
        assert select_reflections([item], situation(query), {"1": scores}).selected == (item.thought,)


def test_partial_substring_cannot_turn_a_new_task_into_an_old_quotation():
    item = candidate(topic="发言", quote="小周没替我接话")
    result = select_reflections([item], situation("快帮我接一句"), {"1": Similarity(.49, .41, .46)})
    assert not result.selected and result.decisions[0].reason == "partial_quote"
    item = candidate(topic="拜访", quote="以后我跟你聊我爸的事，别替他猜心思。")
    assert select_reflections([item], situation("修车铺只来了一个人，我爸倒是坐那儿跟他聊到快天黑。"), {}).selected
    repeated = candidate(topic="problem", content="I can wait when blocked.", scope="When blocked")
    assert not select_reflections([repeated], situation("The road is blocked"), {}).selected
    assert select_reflections([repeated], situation("I am blocked on that problem"), {}).selected

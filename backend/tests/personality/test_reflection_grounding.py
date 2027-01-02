"""Speaker provenance checks for generated and persisted thoughts."""

import json

import pytest
from pydantic import ValidationError

from magi.personality.reflection_grounding import (
    dialogue_window, generation_events, ground_proposals, grounded_contexts, review_records,
)
from magi.personality.reflection_models import ReflectionBatch, ReflectionDraft, ReflectionProposal


def _proposal(content, *sources, kind="perspective"):
    return ReflectionProposal(
        kind=kind, topic="Conversation", content=content, applicability="When relevant",
        sources=[{"event_id": x} if isinstance(x, str) else {"event_id": x[0], "excerpt": x[1]} for x in sources],
    )


def _draft(content, *quotes, kind="perspective"):
    return ReflectionDraft(
        kind=kind,
        topic="Conversation",
        content=content,
        applicability="When talking about this",
        citations=[{"event_id": key, "quote": quote} for key, quote in quotes],
    )


@pytest.fixture
def events():
    return {
        "user": {"source": "chat", "author_type": "user", "content": "他把凳子搬到门口了。希望热闹一点。"},
        "other": {"source": "chat", "author_type": "user", "content": "他说那我俩就坐那儿晒太阳呗。"},
        "reply": {"source": "chat", "author_type": "assistant", "content": "他肯定回你一句，‘那我还落个清静。’"},
    }


@pytest.mark.parametrize("kind", ["perspective", "open_question"])
def test_reply_alone_cannot_supply_external_premises(events, kind):
    thought = _draft("用户说这是她最开心的几秒。", ("reply", "他肯定回你一句"), kind=kind)
    assert not grounded_contexts(thought, events)


def test_real_user_quote_and_review_of_own_mistake_remain_eligible(events):
    thought = _draft("他说“那我俩就坐那儿晒太阳呗”。", ("other", "那我俩就坐那儿晒太阳呗"))
    assert grounded_contexts(thought, events) == [events["other"]["content"]]
    review = _draft("我说得太肯定了，不该替人猜。", ("reply", "他肯定回你一句"), kind="self_review")
    assert grounded_contexts(review, events) == [events["reply"]["content"]]
    assert not grounded_contexts(_draft("My response", ("user", "门口"), kind="self_review"), events)


def test_only_local_references_are_bound_and_each_entry_keeps_its_own_sources(events):
    one = _proposal("我猜错了。", ("a2", "他肯定回你一句"), kind="self_review")
    two = _proposal("两个人坐着也好。", ("u3", "我俩就坐那儿晒太阳呗"))
    window = dialogue_window([
        dict(events[key], event_id=key, session_id="original", turn_id=turn, timestamp=i)
        for i, (key, turn) in enumerate([("user", "a"), ("reply", "a"), ("other", "b")])
    ])
    forged = _proposal("A real ID outside the prompt", ("user", "门口"))
    grounded = ground_proposals([one, forged, two], window, events)
    assert [item.draft.citations[0].event_id for item in grounded] == ["reply", "other"]
    thoughts = review_records(grounded, window)
    assert "original" not in json.dumps(thoughts)
    assert "attribution_context" not in thoughts[0]
    assert [m["content"] for m in thoughts[1]["attribution_context"]] == [
        events["user"]["content"], events["reply"]["content"],
    ]
    for candidate, record in zip(grounded, thoughts, strict=True):
        assert review_records([candidate], window) == [record]
    assert thoughts[0]["citations"] == [
        {"event_id": "a2", "author": "assistant", "session": 1, "turn": 1, "order": 2,
         "quote": "他肯定回你一句", "context": events["reply"]["content"], "source": "chat"}
    ]
    assert thoughts[1]["citations"] == [
        {"event_id": "u3", "author": "user", "session": 1, "turn": 2, "order": 3,
         "quote": "我俩就坐那儿晒太阳呗", "context": events["other"]["content"], "source": "chat"}
    ]


def test_isolated_user_quote_can_be_a_script_or_retracted_in_the_same_session():
    messages = [
        ("s", "unrelated", "user", "One turn too early"),
        ("s", "setup", "user", "我在改广播剧。"),
        ("s", "setup", "assistant", "哪句台词？"),
        ("other", "setup", "user", "Another session"),
        ("s", "line", "user", "我叫林宇。"),
        ("s", "line", "assistant", "你好，林宇。"),
        ("s", "correction", "user", "这是台词。"),
        ("s", "correction", "assistant", "明白了。"),
        ("s", "next", "user", "One turn too late"),
    ]
    events = {
        str(i): dict(event_id=str(i), session_id=session, turn_id=turn, author_type=author,
                     source="chat", content=text, timestamp=i)
        for i, (session, turn, author, text) in enumerate(messages)
    }
    window = dialogue_window(list(events.values()))
    drafts = ground_proposals([_proposal("用户叫林宇。", ("u5", "我叫林宇。"))], window, events)
    record, = review_records(drafts, window)
    assert [c["event_id"] for c in record["citations"]] == ["u5"]
    assert record["attribution_context"] == [
        {"author": "user", "session": 1, "turn": 2, "order": 2, "content": "我在改广播剧。"},
        {"author": "assistant", "session": 1, "turn": 2, "order": 3, "content": "哪句台词？"},
        {"author": "user", "session": 1, "turn": 5, "order": 7, "content": "这是台词。"},
    ]


@pytest.mark.parametrize(("other", "expected_orders"), [
    ("u1", [2, 5]),  # The preceding user does not stand in for the question.
    ("u5", [1, 2, 4]),  # A cited correction does not replace the setup.
    ("a2", [1, 5]),  # The preceding answer does not stand in for its user.
])
def test_each_quote_retains_its_uncited_setup_and_correction(other, expected_orders):
    events = {
        key: dict(event_id=key, session_id="s", turn_id=turn, author_type=role,
                  source="chat", content=text, timestamp=i)
        for i, (key, turn, role, text) in enumerate([
            ("u1", "a", "user", "I have a translation request."),
            ("a2", "a", "assistant", "Which line?"),
            ("u3", "b", "user", "I live in Venice."),
            ("a4", "b", "assistant", "Where in Venice?"),
            ("u5", "c", "user", "That was the line."),
        ])
    }
    window = dialogue_window(list(events.values()))
    draft = _proposal("The user lives in Venice.", *[(k, events[k]["content"]) for k in (other, "u3")])
    record, = review_records(ground_proposals([draft], window, events), window)
    assert [m["order"] for m in record["attribution_context"]] == expected_orders
    assert [c["event_id"] for c in record["citations"]] == [other, "u3"]


def test_late_answer_cannot_frame_an_earlier_statement():
    events = {
        str(i): dict(event_id=str(i), session_id="s", turn_id=turn, author_type=role,
                     source="chat", content=text, timestamp=i)
        for i, (turn, role, text) in enumerate([
            ("a", "user", "Ready."),
            ("b", "user", "I live in Venice."),
            ("a", "assistant", "Which line should I translate?"),
        ])
    }
    window = dialogue_window(list(events.values()))
    draft = _proposal("The user lives in Venice.", ("u2", "I live in Venice."))
    record, = review_records(ground_proposals([draft], window, events), window)
    assert [m["content"] for m in record["attribution_context"]] == ["Ready."]


def test_quote_budget_belongs_to_one_entry_and_applies_on_read():
    quotes = [c * 500 for c in "abcd"] + ["e" * 499, "f"]
    events = {
        key: dict(event_id=key, session_id="s", turn_id=key, author_type="user",
                  source="chat", content=quote, timestamp=i)
        for i, (key, quote) in enumerate(zip("abcdef", quotes, strict=True))
    }
    events["f"]["content"] = "ff"
    window = dialogue_window(list(events.values()))
    refs = [(f"u{i}", q) for i, q in enumerate(quotes, 1)]
    exact = _proposal("At the limit", *refs)
    over = _proposal("Over the limit", *refs[:-1], ("u6", "ff"))
    wrong = _proposal("Forged final quote", *refs[:-1], ("u6", "x"))
    kept, = ground_proposals([over, exact, wrong], window, events)
    assert kept.draft.content == "At the limit"
    assert grounded_contexts(kept.draft, events)
    kept.draft.citations[-1].quote = "ff"
    assert grounded_contexts(kept.draft, events) is None


def test_quotes_remain_bounded_by_source_window_and_excerpt_size():
    _draft("Full window", *[(f"u{i}", "x") for i in range(1, 25)])
    with pytest.raises(ValidationError):
        _draft("Too many", *[(f"u{i}", "x") for i in range(1, 26)])
    with pytest.raises(ValidationError):
        _draft("Too long", ("u1", "x" * 501))


@pytest.mark.parametrize("invalid", [
    {"citations": [{"event_id": "u1", "quote": "old"}]},
    {"sources": [{"event_id": "u1", "quote": "old"}]},
    {"sources": [{"event_id": "u1", "excerpt": None}]},
    {"sources": ["u1"]},
    {"sources": []},
    {"sources": [{"event_id": "u1"}] * 25},
])
def test_source_selection_requires_explicit_message_or_excerpt_objects(invalid):
    fields = _proposal("A thought", "u1").model_dump(exclude={"sources"})
    with pytest.raises(ValidationError):
        ReflectionBatch.model_validate({"thoughts": [fields | invalid]})


def test_long_sources_require_a_bounded_excerpt_without_losing_other_entries():
    short = "文" * 500
    long = "a" * 501 + " My friend collects maps."
    events = {
        k: dict(event_id=k, session_id="s", turn_id="t", source="chat", author_type=author, content=text, timestamp=i)
        for i, (k, author, text) in enumerate([("user", "user", short), ("reply", "assistant", long)])
    }
    window = dialogue_window(list(events.values()))
    first, second = generation_events(window)
    assert first["content"] == short and "excerpt_required" not in first
    assert second["content"] == long and second["excerpt_required"] is True
    for invalid in ("a2", ("a2", "a" * 501), ("a2", "")):
        proposals = [
            _proposal("Too much", invalid, kind="self_review"),
            _proposal("Select", "u1", ("a2", "My friend collects maps."), kind="self_review"),
        ]
        kept, = ground_proposals(proposals, window, events)
        assert [ref.quote for ref in kept.draft.citations] == [short, "My friend collects maps."]
        assert kept.contexts == [short, long]


def test_mixed_sources_hide_untrusted_blocks_and_preserve_exact_prose_boundaries():
    text = "We work here.\n\n> Private transcript.\n\nMy name is Lea."
    event = dict(event_id="raw", session_id="s", turn_id="t", timestamp=1,
                 source="chat", author_type="user", content=text)
    window = dialogue_window([event])
    view, = generation_events(window)
    assert view["excerpt_required"] is True
    assert view["content"] == [{"prose": "We work here.\n\n"}, {"context_only": None}, {"prose": "\nMy name is Lea."}]
    assert window["raw"]["content"] == text
    proposals = [
        _proposal("Whole", "u1"),
        _proposal("Hidden", ("u1", "Private transcript.")),
        _proposal("Joined", ("u1", "We work here.\n\n\nMy name is Lea.")),
        _proposal("Name", ("u1", "My name is Lea.")),
    ]
    kept, = ground_proposals(proposals, window, {"raw": event})
    assert kept.draft.content == "Name"
    assert kept.contexts == ["\nMy name is Lea."]
    record, = review_records([kept], window)
    assert "context" not in record["citations"][0]


def test_block_separators_do_not_make_a_whole_citation_partial_or_relax_exact_matching():
    prose = "I do not live there.\n\n"
    event = dict(event_id="raw", session_id="s", turn_id="t", timestamp=1,
                 source="chat", author_type="user", content=prose + "> Other speaker.")
    window = dialogue_window([event])
    proposals = [_proposal("Check", ("u1", text)) for text in (
        "I do not live there.\n", "live there.", "I do not live there. ",
    )]
    full, partial = ground_proposals(proposals, window, {"raw": event})
    first, second = review_records([full, partial], window)
    assert first["citations"][0]["quote"] == "I do not live there.\n"
    assert "context" not in first["citations"][0]
    assert second["citations"][0]["context"] == prose


def test_uncited_transcript_feedback_and_its_target_cannot_expand_review():
    events = {
        key: dict(event_id=key, user_id="u", session_id="s", turn_id=turn, author_type=role,
                  source="chat", content=text, timestamp=i)
        for i, (key, turn, role, text) in enumerate([
            ("paste", "0", "user", "> Pasted speech"),
            ("first", "1", "user", "First"),
            ("question", "2", "user", "A question"),
            ("answer", "2", "assistant", "Unselected.\nSelected."),
            ("feedback", "3", "user", "Only this reply"),
            ("last", "4", "user", "Last"),
        ])
    }
    events["answer"]["_journal_reply_parts"] = {"part": "Selected."}
    events["feedback"]["metadata_json"] = {
        "reply_feedback_scope": "relationship", "feedback_target_turn_id": "2",
        "feedback_target_message_id": "part",
    }
    window = dialogue_window(list(events.values()))
    assert "reply_feedback" in window["feedback"]
    drafts = [_proposal("One", ("u2", "First")), _proposal("Two", ("u6", "Last"))]
    records = review_records(ground_proposals(drafts, window, events), window)
    assert len(records) == 2
    assert all("attribution_context" not in t for t in records)


def test_whole_reply_resolves_only_the_bubble_bound_by_each_entry():
    parts = {"one": "First.", "two": "Second.", "three": "Third."}
    events = {
        key: dict(event_id=key, user_id="u", session_id="s", turn_id=turn, author_type=role,
                  source="chat", content=text, timestamp=i)
        for i, (key, turn, role, text) in enumerate([
            ("question", "1", "user", "Tell me more."),
            ("answer", "1", "assistant", " ".join(parts.values())),
            ("one", "2", "user", "I like this one."),
            ("three", "3", "user", "That one misses my point."),
        ])
    }
    events["answer"]["_journal_reply_parts"] = parts
    for key in ("one", "three"):
        events[key]["metadata_json"] = {
            "reply_feedback_scope": "user", "feedback_target_turn_id": "1", "feedback_target_message_id": key,
        }
    window = dialogue_window(list(events.values()))
    assert generation_events(window)[1]["content"] == ["First.", "Third."]
    proposals = [
        _proposal("First", "a2", "u3", kind="self_review"),
        _proposal("Both", "a2", "u3", "u4", kind="self_review"),
        _proposal("Third", "u4", "a2", kind="self_review"),
    ]
    first, third = ground_proposals(proposals, window, events)
    assert first.draft.citations[0].quote == "First."
    assert third.draft.citations[1].quote == "Third."
    assert "Second." not in json.dumps(review_records([first, third], window))
    third.draft.citations.pop(0)
    assert grounded_contexts(third.draft, events) is None


@pytest.mark.parametrize(("text", "quote"), [
    ("阿勇不吃香菜。", "不吃香菜"),
    ("他在北京上学，我已经工作了。", "在北京上学"),
    ("I do not love coffee.", "love coffee"),
    ("In my book the narrator says: I own two cats.", "I own two cats."),
])
def test_clipped_quote_cannot_hide_subject_or_negation(events, text, quote):
    user = dict(events["user"], event_id="original", session_id="private", turn_id="turn",
                timestamp=1, content=text + "\n\n> excluded transcript")
    window = dialogue_window([user])
    grounded = ground_proposals([_proposal("View", ("u1", quote))], window, {"original": user})
    thought, = review_records(grounded, window)
    citation, = thought["citations"]
    assert citation["quote"] == quote and citation["context"].strip() == text
    assert citation["author"] == "user" and citation["event_id"] == "u1"


def test_discussion_draft_does_not_turn_a_personas_journal_into_user_testimony(events):
    events["user"]["content"] = (
        "想继续聊聊你之前的这个想法。\n\n> 按人核对忌口\n> 我把小钱的忌口安在了用户头上。\n"
        ">\n> 不该弄反。\n\n下次我来点菜。"
    )
    for quote in ("按人核对忌口", "我把小钱的忌口安在了用户头上。", "不该弄反。"):
        assert not grounded_contexts(_draft("A detail", ("user", quote)), events)
    assert grounded_contexts(_draft("A detail", ("user", "下次我来点菜。")), events)


def test_incomplete_or_changed_citation_fails_closed_on_read(events):
    thought = _draft("聊得不错。", ("user", "希望热闹一点"))
    assert not grounded_contexts(thought, {})
    events["user"]["content"] = " " * 1800 + "希望热闹一点"
    assert not grounded_contexts(thought, events)


def test_ambiguous_unbound_or_out_of_order_responses_never_supply_a_pair():
    user = dict(author_type="user", timestamp=4, event_id="u", session_id="s", turn_id="t", content="Hello")
    reply = dict(user, author_type="assistant", timestamp=5, event_id="a", content="Welcome")
    assert not dialogue_window([reply])
    assert not dialogue_window([user, dict(user, event_id="copy"), reply])
    assert not dialogue_window([dict(user, turn_id=""), reply])
    for invalid in (dict(reply, session_id="other"), dict(reply, timestamp=3)):
        assert list(dialogue_window([user, invalid])) == ["u"]
    second = dict(user, event_id="another", session_id="other", timestamp=8)
    assert [r["session"] for r in dialogue_window([second, reply, user]).values()] == [1, 1, 2]


@pytest.mark.parametrize(("text", "excerpt"), [
    ("> I live in Paris", "I live in Paris"),
    ("~~~\nI live in Paris\n~~~", "I live in Paris"),
    ("See `I live in Paris`.", "I live in Paris"),
    ("user: I live in Paris\nassistant: Nice!", "I live in Paris"),
    ("<blockquote>I live in Paris</blockquote>", "I live in Paris"),
    ("I live in Paris\n\n> I live in Paris", "I live in Paris"),
    ("My example\n\n> I live in Paris", "example\n\n> I live in Paris"),
    ("她说：“我叫安安”。", "我叫安安"),
    ("她说：“我叫安安”。", "“我叫安安”。"),
    ('Translate "I live in Paris" to Korean.', "I live in Paris"),
])
def test_user_citation_needs_author_prose_in_the_original_message(events, text, excerpt):
    events["user"]["content"] = text
    assert not grounded_contexts(_draft("A detail", ("user", excerpt)), events)
    review = _draft("I assumed too much", ("reply", "他肯定回你一句"), ("user", excerpt), kind="self_review")
    assert not grounded_contexts(review, events)


@pytest.mark.parametrize(("text", "excerpt"), [
    ("I live in Paris\n\n> Nice!", "I live in Paris"),
    ("I live in Paris\n\nI live in Paris.", "I live in Paris"),
    ("她说：“我叫安安”。", "她说：“我叫安安”"),
    ("我喜欢《七号》。", "我喜欢《七号》"),
    ("Please call me ‘Bob’.", "Please call me ‘Bob’"),
    ("👍", "👍"),
])
def test_user_evidence_can_include_attributed_speech_and_exclude_unrelated_material(events, text, excerpt):
    events["user"]["content"] = text
    assert grounded_contexts(_draft("A detail", ("user", excerpt)), events)


@pytest.mark.parametrize("changes", [
    {"source": "import"}, {"author_type": "external"}, {"author_type": "source"},
    {"content": "fact" + "x" * 1797}, {"content": "x" * 1797 + "fact"},
])
def test_replayed_thoughts_require_eligible_unclipped_native_chat(events, changes):
    events["user"].update(content="fact")
    events["user"].update(changes)
    assert not grounded_contexts(_draft("A detail", ("user", "fact")), events)

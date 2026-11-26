from benchmark.passive_recall.openclaw import score


def test_peer_requires_each_cited_note_and_its_answer_within_five():
    evidence = {"memory/a.md": "four pots", "memory/b.md": "North Hall"}
    a = {"path": "memory/a.md", "snippet": "The photo shows four pots"}
    b = {"path": "memory/b.md", "snippet": "The workshop was at North Hall"}
    unrelated = {"path": "memory/c.md", "snippet": "North Hall"}
    cases = [
        ("joint", "complete", evidence),
        ("joint", "past limit", evidence),
        ("joint", "wrong citation", evidence),
        ("joint", "missing text", evidence),
        ("recent_window", "structured filter", evidence),
    ]
    result = score(
        cases,
        {
            "complete": [a, unrelated, b],
            "past limit": [a, *[unrelated] * 4, b],
            "wrong citation": [a, unrelated],
            "missing text": [a, {"path": "memory/b.md", "snippet": "The workshop was recorded"}],
        },
    )
    assert result == {"joint": {"cases": 4, "top1": 0, "top5": 1, "ranks": [3, None, None, None]}}

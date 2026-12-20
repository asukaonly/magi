"""Verify that preference, recognition and following instructions stay separate."""

import json
from collections import Counter

import pytest

from benchmark.persona.panel import FOLDS, decode_match, export, packets
from benchmark.persona.suite import PANEL, SLUGS, jobs


def _rows():
    rows = []
    for label, slugs in (("old", SLUGS), ("new", SLUGS[:1])):
        for _, scene, slug in jobs([s["id"] for s in PANEL], 1, slugs):
            for i, q in enumerate(scene["turns"], 1):
                rows.append(
                    {
                        "label": label,
                        "model": "private-model",
                        "repeat": 1,
                        "scene": scene["id"],
                        "slug": slug,
                        "turn": i,
                        "question": q,
                        "answer": f"Echo-01，七号。苏眠！司辰？{label}-{SLUGS.index(slug)}-{i}",
                    }
                )
    return rows


def test_panel_is_blind_balanced_and_holds_out_topics():
    forms, key = packets(_rows(), "old", "new", SLUGS[0], 73)
    assert Counter(x["kind"] for x in forms) == {"choice": 16, "match": 4, "pair": 11}
    assert all(
        name not in str(forms)
        for name in (*SLUGS, "private-model", "Echo-01", "七号", "苏眠", "司辰")
    )
    for form in forms:
        truth = key[form["code"]]
        if form["kind"] == "choice":
            assert sorted(r.split("？")[-1] for r in form["options"]) == sorted(
                [truth["label"] + "-0-1", "old-1-1", "old-2-1", "old-3-1"]
            )
        if form["kind"] != "match":
            continue
        assert {q for q, _ in form["reference"]}.isdisjoint(
            q for q, _ in form["queries"]
        )
        assert Counter(x[1] for x in truth["truth"]) == dict.fromkeys(SLUGS, 4)
        assert {s for s, _ in truth["truth"]} in [set(fold) for fold in FOLDS]
        guesses = "".join(
            "ABCD"[truth["order"].index(slug)] for _, slug in truth["truth"]
        )
        assert all(actual == guess for _, actual, guess in decode_match(truth, guesses))
        assert sum(g == "?" for _, _, g in decode_match(truth, "X" * 16)) == 16
        with pytest.raises(ValueError):
            decode_match(truth, "A" * 15)


def test_pair_keeps_each_history_and_reverses_versions(tmp_path):
    rows = _rows()
    forms, key = packets(rows, "old", "new", SLUGS[0], 73)
    reverse, _ = packets(rows, "old", "new", SLUGS[0], 73, reverse=True)
    for first, second in zip(forms, reverse, strict=True):
        if first["kind"] != "pair":
            assert first == second
            continue
        assert first["replies"] == second["replies"][::-1]
        for label, replies in zip(
            key[first["code"]]["order"], first["replies"], strict=True
        ):
            assert len(replies) == len(first["questions"])
            assert all(
                reply.endswith(f"{label}-0-{i}") for i, reply in enumerate(replies, 1)
            )
    (tmp_path / "answers.jsonl").write_text("\n".join(map(json.dumps, rows)))
    export(tmp_path, "old", "new", SLUGS[0], 73, False)
    pair = json.loads(
        (tmp_path / "panel-73-direct/pair.jsonl").read_text().splitlines()[0]
    )
    assert pair["natural"] == pair["respects_A"] == pair["respects_B"] == ""
    assert "order" not in pair and "label" not in pair


def test_refuse_misaligned_sources():
    rows = _rows()
    for data in (
        rows[:-1],
        rows + rows[:1],
        [*rows[:-1], {**rows[-1], "question": "changed"}],
    ):
        with pytest.raises(ValueError):
            packets(data, "old", "new", SLUGS[0], 1)
    with pytest.raises(ValueError):
        jobs(["H01"], 1, (SLUGS[0], SLUGS[0]))

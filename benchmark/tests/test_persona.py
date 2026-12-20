"""Offline tests for the persona evaluation harness."""

import asyncio
import json

import httpx
import pytest

from benchmark.persona import run
from benchmark.persona.blind import blind_rows
from benchmark.persona.run import Budget, Meter
from benchmark.persona.suite import PROBES, SCENES, SLUGS, check, jobs


def test_balanced_frozen_suite_and_blinding():
    ids = [scene["id"] for scene in SCENES]
    assert len(set(ids)) == 20
    assert len(jobs(ids, 3)) == 240
    assert len({scene["topic"] for scene in SCENES if scene["id"] in PROBES}) == 10
    assert len({(r, s["id"], name) for r, s, name in jobs(ids, 3)}) == 240
    rows = [
        {
            "scene": "15",
            "key": "secret",
            "answer": "七号‖Echo-01，苏眠！司辰 OK？",
            "turn": 1,
        }
    ]
    samples, key = blind_rows(rows, seed=23)
    assert samples[0]["reply"] == "ok"
    assert "帆船" in samples[0]["context"]
    assert "secret" not in str(samples)
    assert key[samples[0]["code"]] == "secret"
    assert check("18", 1, "230") is True
    assert check("18", 1, "230 元") is False
    assert check("17", 1, "请发一下清单") is True
    assert check("17", 1, "字" * 16) is False
    assert check("16", 1, "得五桌。") is True
    assert check("01", 1, "嗯") is None


def test_meter_reserves_before_dispatch_and_restores_after_interruption(tmp_path):
    path = tmp_path / "budget.jsonl"
    request = httpx.Request(
        "POST",
        "https://api.openai.com/v1/responses",
        json={"model": "gpt-6.2-sol", "max_output_tokens": 512},
    )
    budget = Budget(path, 0.01)
    first = Meter("openai", budget, "a")
    asyncio.run(first.reserve(request))
    with pytest.raises(RuntimeError):
        asyncio.run(Meter("openai", budget, "b").reserve(request))
    with pytest.raises(RuntimeError):
        first.settle()
    assert Budget(path, 0.01).spent == first.held
    first.usage = {"prompt_tokens": 500, "completion_tokens": 25, "total_tokens": 550}
    assert first.settle() == pytest.approx(0.00175)
    assert Budget(path, 0.01).spent == pytest.approx(0.00175)
    with pytest.raises(RuntimeError):
        asyncio.run(Meter("grok", budget, "c").reserve(request))
    with pytest.raises(ValueError):
        Budget(path, float("nan"))


def test_isolated_multi_turn_and_resume(tmp_path, monkeypatch):
    histories = []

    async def generate(provider, slug, history, message, meter, *, core_only):
        histories.append(list(history))
        meter.held = 0.001
        meter.budget.charge(meter.key, meter.held)
        meter.usage = {"prompt_tokens": 100, "completion_tokens": 10}
        return slug

    monkeypatch.setattr(run, "sample", generate)
    args = run.argparse.Namespace(
        output=tmp_path,
        label="C",
        usd=1,
        scenes=["19"],
        panel=False,
        personas=SLUGS,
        rounds=1,
        providers=["openai"],
        concurrency=2,
        core_only=False,
    )
    asyncio.run(run.run(args))
    asyncio.run(run.run(args))
    assert len(histories) == 12
    assert histories.count([]) == 4
    rows = [
        json.loads(line)
        for line in (tmp_path / "answers.jsonl").read_text().splitlines()
    ]
    for history, row in zip(histories, rows):
        assert len(history) == (row["turn"] - 1) * 2
        assert all(
            t["content"] == row["slug"] for t in history if t["role"] == "assistant"
        )


def test_judge_sees_no_source_labels_and_can_abstain_or_repeat():
    from benchmark.persona.judge import packet, parse
    from benchmark.persona.suite import SLUGS

    item = {"code": "hidden", "context": "question", "reply": "answer"}
    system, content, order = packet([item] * 3, 7)
    assert "hidden" not in content and "hidden" not in system
    assert json.loads(content)[0] == [1, "question", "answer"]
    assert parse("1A\n2A\n3X", 3, order) == [SLUGS[order[0]], SLUGS[order[0]], "?"]
    for invalid in ("1A", "1A 1B 2X", "2X 1C"):
        with pytest.raises(ValueError):
            parse(invalid, 2, order)

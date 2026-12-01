import json

import pytest

from benchmark.longmemeval.cloud_usage import summarize_usage


def _row(stage, usage, model="gpt-6-luna", status=200):
    return {
        "stage": stage,
        "usage": usage,
        "status": status,
        "start": 1_796_144_400,
        "model": model,
    }


def _ledger(out, arm, name, *rows):
    case = out / arm / name
    case.mkdir(parents=True)
    (case / "usage.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return case


def test_responses_and_chat_subtotals_are_included_once_and_stages_remain_separate(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("MAGI_HOME", str(tmp_path / "isolated"))
    out = tmp_path / "out"
    local = out / "l1" / "one"
    local.mkdir(parents=True)
    (local / "ingest.json").write_text('{"status":"complete"}')
    responses = {
        "input_tokens": 200_000,
        "output_tokens": 100,
        "input_tokens_details": {
            "cached_tokens": 20_000,
            "cache_write_tokens": 100_000,
            "cache_write_tokens_details": {
                "ttl_30m_tokens": 75_000,
                "ttl_12h_tokens": 25_000,
            },
        },
        "output_tokens_details": {"reasoning_tokens": 90},
        "total_tokens": 200100,
    }
    chat = {
        "prompt_tokens": 200_000,
        "completion_tokens": 75,
        "prompt_tokens_details": {
            "cached_tokens": 100_000,
            "cache_write_tokens": 60_000,
        },
        "completion_tokens_details": {"reasoning_tokens": 20},
        "total_tokens": 200075,
    }
    case = _ledger(
        out,
        "full",
        "one",
        _row("ingest", responses),
        _row("query", chat),
        _row("probe", chat),
    )
    (case / "query.json").write_text("{}")
    result = summarize_usage(out)
    assert result["arms"]["l1"]["stages"]["ingest"]["zero_call_completed_cases"] == [
        "one"
    ]
    assert result["arms"]["l1"]["total"]["estimated_usd"] == 0
    full = result["arms"]["full"]
    assert full["stages"]["query"]["completed_cases"] == ["one"]
    assert full["stages"]["ingest"]["calls"] == full["stages"]["query"]["calls"] == 1
    total = result["total"]
    assert total == full["total"]
    assert total["calls"] == 2
    assert total["total_tokens"] == 400175
    assert total["input_tokens"] == 400000
    assert total["output_tokens"] == 175
    assert total["reasoning_tokens"] == 110
    assert total["cache_read_tokens"] == 120000
    assert total["cache_write_tokens"] == 160000
    assert total["cache_write_12h_tokens"] == 25000
    # Each call is below the repository catalog's long-input price threshold.
    input_cost = (120000 * 0.1 + 120000 * 0.01 + 135000 * 0.125 + 25000 * 0.25) / 1e6
    assert total["estimated_usd"] == pytest.approx(input_cost + 175 * 0.5 / 1e6)
    assert result["excluded_stages"]["probe"]["total_tokens"] == 200075
    assert result["row_issues"] == []


def test_missing_usage_and_unknown_prices_remain_distinct_from_zero_cost(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("MAGI_HOME", str(tmp_path / "isolated"))
    _ledger(
        tmp_path,
        "l1",
        "one",
        _row("query", {"input_tokens": 100, "output_tokens": 2}),
        _row("query", None, status=429),
        _row(
            "query",
            {"prompt_tokens": 12, "completion_tokens": 3},
            model="unknown-model",
        ),
        _row("query", {"input_tokens": 0}),
    )
    result = summarize_usage(tmp_path)
    assert result["total"]["total_tokens"] == 117
    assert result["total"]["failed_calls"] == 1
    assert result["total"]["missing_usage_calls"] == 2
    assert result["total"]["unpriced_calls"] == 3
    assert result["total"]["estimated_usd"] is None
    assert result["total"]["known_estimated_usd"] > 0
    assert [(row["file"], row["line"]) for row in result["row_issues"]] == [
        ("l1/one/usage.jsonl", 2),
        ("l1/one/usage.jsonl", 3),
        ("l1/one/usage.jsonl", 4),
    ]


def test_invalid_ledger_line_identifies_the_case_and_line(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGI_HOME", str(tmp_path / "isolated"))
    case = _ledger(tmp_path, "l1", "one")
    (case / "usage.jsonl").write_text('{"stage": "query", "status": 502}\n{"stage":')
    with pytest.raises(ValueError, match="l1/one/usage.jsonl:2"):
        summarize_usage(tmp_path)

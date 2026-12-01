"""Summarize paired LongMemEval relay ledgers at repository OpenAI list prices."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from magi.config.llm_registry import LLMProviderRegistryModel

_CATALOG = (
    Path(__file__).resolve().parents[2] / "backend" / "configs" / "llm_providers.yaml"
)
_STAGES = ("ingest", "query")
_ARMS = ("l1", "full")
_COUNTS = (
    "calls",
    "failed_calls",
    "missing_usage_calls",
    "unpriced_calls",
    "input_tokens",
    "output_tokens",
    "reasoning_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cache_write_1h_tokens",
    "cache_write_12h_tokens",
)


def _tokens(obj: dict, key: str, *, required: bool = False) -> int:
    value = obj.get(key) if required else obj.get(key, 0)
    if type(value) is not int or value < 0:
        raise ValueError(f"Invalid {key}")
    return value


def _detail(obj: dict, key: str) -> dict:
    value = obj.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Invalid {key}")
    return value


def _usage_counts(usage: Any) -> dict[str, int]:
    if not isinstance(usage, dict):
        raise ValueError("Missing provider usage")
    inp, out = (
        ("input_tokens", "output_tokens")
        if "input_tokens" in usage
        else ("prompt_tokens", "completion_tokens")
    )
    details = _detail(usage, inp + "_details")
    output_details = _detail(usage, out + "_details")
    ttl = _detail(details, "cache_write_tokens_details")
    write = (
        _tokens(details, "cache_write_tokens")
        if "cache_write_tokens" in details
        else sum(
            _tokens(ttl, key)
            for key in ttl
            if key.startswith("ttl_") and key.endswith("_tokens")
        )
    )
    result = {
        "input_tokens": _tokens(usage, inp, required=True),
        "output_tokens": _tokens(usage, out, required=True),
        "reasoning_tokens": _tokens(output_details, "reasoning_tokens"),
        "cache_read_tokens": _tokens(details, "cached_tokens"),
        "cache_write_tokens": write,
        "cache_write_1h_tokens": _tokens(ttl, "ttl_1h_tokens"),
        "cache_write_12h_tokens": _tokens(ttl, "ttl_12h_tokens"),
    }
    if result["cache_read_tokens"] + write > result["input_tokens"]:
        raise ValueError("Cache usage exceeds total input tokens")
    if result["cache_write_1h_tokens"] + result["cache_write_12h_tokens"] > write:
        raise ValueError("Cache duration subtotals exceed cache write tokens")
    if result["reasoning_tokens"] > result["output_tokens"]:
        raise ValueError("Reasoning tokens exceed total output tokens")
    return result


def _measure(
    row: dict, registry: LLMProviderRegistryModel
) -> tuple[Counter, str | None]:
    status = row.get("status")
    result = Counter(
        calls=1, failed_calls=int(type(status) is not int or not 200 <= status < 300)
    )
    try:
        usage = _usage_counts(row.get("usage"))
    except ValueError as exc:
        result.update(missing_usage_calls=1, unpriced_calls=1)
        return result, str(exc)
    result.update(usage)
    start = row.get("start")
    model = row.get("model")
    if (
        not isinstance(model, str)
        or not model
        or type(start) not in (int, float)
        or not math.isfinite(start)
    ):
        result["unpriced_calls"] = 1
        return result, "Missing request model or timestamp"
    from magi.llm.pricing import calculate_chat_cost

    amount, currency = calculate_chat_cost(
        provider="openai",
        model=model,
        prompt_tokens=usage["input_tokens"],
        completion_tokens=usage["output_tokens"],
        cache_read_tokens=usage["cache_read_tokens"],
        cache_write_tokens=usage["cache_write_tokens"],
        cache_write_1h_tokens=usage["cache_write_1h_tokens"],
        cache_write_12h_tokens=usage["cache_write_12h_tokens"],
        requested_at=start,
        endpoint_host="api.openai.com",
        service_tier="default",
        registry=registry,
    )
    if amount is None or currency != "USD":
        result["unpriced_calls"] = 1
        return result, "No applicable USD list price for this model and usage"
    result["known_estimated_usd"] = amount
    return result, None


def _as_report(counts: Counter) -> dict:
    cost = round(counts["known_estimated_usd"], 12)
    return {
        **{key: counts[key] for key in _COUNTS},
        "total_tokens": counts["input_tokens"] + counts["output_tokens"],
        "estimated_usd": None if counts["unpriced_calls"] else cost,
        "known_estimated_usd": cost,
    }


def summarize_usage(out_dir: Path) -> dict:
    """Return recorded call totals under out/{l1,full}/{case}, including retry attempts."""
    if not out_dir.is_dir():
        raise FileNotFoundError(out_dir)
    # Loading the product pricing package initializes the backend logger. A cold
    # standalone reader gets its own runtime directory instead of touching user state.
    if not os.environ.get("MAGI_HOME") and "magi.llm.pricing" not in sys.modules:
        with tempfile.TemporaryDirectory(prefix="magi-cloud-usage-") as runtime:
            finished = subprocess.run(
                [sys.executable, __file__, str(out_dir.resolve())],
                check=True,
                env={**os.environ, "MAGI_HOME": runtime},
                stdout=subprocess.PIPE,
                text=True,
            )
        return json.loads(finished.stdout)
    registry_bytes = _CATALOG.read_bytes()
    registry = LLMProviderRegistryModel.model_validate(yaml.safe_load(registry_bytes))
    arms = {}
    row_issues = []
    excluded: dict[str, Counter] = {}
    combined: Counter = Counter()
    for arm in _ARMS:
        totals = {stage: Counter() for stage in _STAGES}
        completed = {stage: [] for stage in _STAGES}
        zero_calls = {stage: [] for stage in _STAGES}
        for case in sorted((out_dir / arm).glob("*")):
            if not case.is_dir():
                continue
            ledger = case / "usage.jsonl"
            case_calls: Counter = Counter()
            if ledger.exists():
                with ledger.open(encoding="utf-8") as stream:
                    for line_no, line in enumerate(stream, start=1):
                        try:
                            row = json.loads(line)
                            if not isinstance(row, dict) or not isinstance(
                                row.get("stage"), str
                            ):
                                raise ValueError("Missing relay stage")
                        except ValueError as exc:
                            raise ValueError(f"{ledger}:{line_no}: {exc}") from exc
                        stage = row["stage"]
                        case_calls[stage] += 1
                        counts, issue = _measure(row, registry)
                        if stage in totals:
                            totals[stage].update(counts)
                        else:
                            excluded.setdefault(stage, Counter()).update(counts)
                        if issue:
                            row_issues.append(
                                {
                                    "file": str(ledger.relative_to(out_dir)),
                                    "line": line_no,
                                    "stage": stage,
                                    "status": row.get("status"),
                                    "model": row.get("model"),
                                    "reason": issue,
                                }
                            )
            for stage in _STAGES:
                if (case / f"{stage}.json").is_file():
                    completed[stage].append(case.name)
                    if not case_calls[stage]:
                        zero_calls[stage].append(case.name)
        arm_total: Counter = Counter()
        for counts in totals.values():
            arm_total.update(counts)
        combined.update(arm_total)
        arms[arm] = {
            "total": _as_report(arm_total),
            "stages": {
                stage: {
                    **_as_report(counts),
                    "completed_cases": completed[stage],
                    "zero_call_completed_cases": zero_calls[stage],
                }
                for stage, counts in totals.items()
            },
        }
    return {
        "price_basis": {
            "provider": "openai",
            "endpoint_host": "api.openai.com",
            "service_tier": "default",
            "catalog": "backend/configs/llm_providers.yaml",
            "catalog_sha256": hashlib.sha256(registry_bytes).hexdigest(),
            "kind": "per_request_list_price_estimate",
        },
        "arms": arms,
        "total": _as_report(combined),
        "excluded_stages": {
            stage: _as_report(counts) for stage, counts in sorted(excluded.items())
        },
        "row_issues": row_issues,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "out_dir",
        type=Path,
        help="Directory containing the l1 and full case directories",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            summarize_usage(args.out_dir), indent=2, ensure_ascii=False, allow_nan=False
        )
    )


if __name__ == "__main__":
    main()

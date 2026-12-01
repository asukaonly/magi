"""Compare provider-bound ingestion requests for the frozen paired cloud experiment.

Use the currently selected Magi sources from PYTHONPATH. This runs the real L2/L3
prompt builders and provider client in isolated subprocesses. The SDK
transport captures request fingerprints offline, before any network connection.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

import httpx
import yaml

MODEL = "gpt-6-luna"
FIXTURE = "The library reading group meets on Thursday to discuss a novel about a lighthouse."
VARIANTS = ("loopback_ingest", "cloud_ingest", "cloud_model_profile")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_config(home: Path, variant: str) -> None:
    from benchmark.longmemeval.cloud_meter import isolated_llm_settings

    profile = variant == "cloud_model_profile"
    provider = "openai" if profile else "benchmark-cloud"
    provider_type = "openai" if profile else "custom"
    url = (
        "http://127.0.0.1:11111/v1"
        if variant == "loopback_ingest"
        else "http://magi-benchmark.invalid/v1"
    )
    selection = {"provider_id": provider, "model": MODEL}
    settings = {
        "providers": {
            provider: {
                "provider_type": provider_type,
                "enabled": True,
                "api_format": "openai",
                "base_url": url,
                "api_key": "offline-fixture",
                "custom_models": [MODEL],
                "custom_default_model": MODEL,
            }
        },
        "selections": {
            name: selection for name in ("core", "auxiliary", "memory_summarizer")
        },
        "temperature": 0.0,
    }
    config_dir = home / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    target = config_dir / "llm.yaml"
    target.write_text(yaml.safe_dump(settings))
    if profile:
        registry = (
            Path(__file__).resolve().parents[2] / "backend/configs/llm_providers.yaml"
        )
        target.write_text(
            yaml.safe_dump(
                isolated_llm_settings(target, "core", registry, url, "offline-fixture")
            )
        )


class RequestCaptured(BaseException):
    """Stop at the SDK transport before retry or response processing."""


async def capture(variant: str, home: Path) -> dict[str, str]:
    from openai import AsyncOpenAI
    from magi.config import get_config
    from magi.config.models import LLMScenario
    from magi.llm.factory import create_scenario_llm_pool
    from magi.memory.l2.entities.models import (
        L2EntityCandidate,
        L2EntityResolutionMention,
    )
    from magi.memory.l2.llm_service import L2LLMService
    from magi.memory.l2.models import L2BatchEvent, L2EventWindow
    from magi.memory.l3.temporal_llm_service import TemporalSummaryLLMService
    from magi.memory.privacy_filter import is_local_llm_endpoint

    write_config(home, variant)
    event = {
        "event_id": "fixture-1",
        "content": FIXTURE,
        "event_type": "UserMessage",
        "memory_domain": "user_authored",
        "source": "chat",
        "importance_score": 0.8,
        "timestamp": 105.0,
    }
    pool = create_scenario_llm_pool(get_config())
    requests: dict[str, str] = {}

    def intercept(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/responses":
            raise ValueError("Unexpected model API")
        body = json.dumps(
            json.loads(request.content),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        requests[name] = digest(body.encode())
        raise RequestCaptured()

    async with httpx.AsyncClient(transport=httpx.MockTransport(intercept)) as http:
        for scenario in (LLMScenario.AUXILIARY, LLMScenario.MEMORY_SUMMARIZER):
            adapter = pool.get(scenario)
            if is_local_llm_endpoint(adapter.base_url) != (variant == "loopback_ingest"):
                raise ValueError(
                    "The experiment requires opposite receiving-provider classifications"
                )
            await adapter._client.close()
            adapter._client = AsyncOpenAI(
                api_key="offline-fixture", base_url=adapter.base_url, http_client=http
            )

        l2 = L2LLMService(pool)
        l3 = TemporalSummaryLLMService(scenario_llm_pool=pool)
        pack = l3.build_evidence_pack(
            events=[event], summary_category="day", period_start=100.0, period_end=200.0
        )
        window = L2EventWindow(
            events=[
                L2BatchEvent(event_id="fixture-1", content=FIXTURE, author_type="user")
            ]
        )
        calls = {
            "l2_phase1": lambda: l2.extract_phase1(
                event_window=window,
                focal_subject={"entity_ref": "user:fixture", "entity_type": "user"},
            ),
            "l2_entity_resolution": lambda: l2.resolve_entity(
                mention=L2EntityResolutionMention(
                    mention_text="Person", context_text=FIXTURE
                ),
                candidate_entities=[L2EntityCandidate("sample", "Person", "person")],
                source="chat",
            ),
            "l3_prose": lambda: l3._model_client.call_prose_model(pack),
            "l3_structure": lambda: l3._model_client.call_structure_model(
                pack, prose_content="Sample summary."
            ),
            "l3_repair": lambda: l3._model_client.call_repair_model(
                pack,
                draft="Sample summary.",
                issues=[{"reason": "source grounding"}],
                timeout_seconds=120.0,
                disable_thinking=True,
            ),
            "l3_single_pass": lambda: l3._model_client.call_model(pack),
        }
        for name, make_call in calls.items():
            try:
                await make_call()
            except RequestCaptured:
                continue
            raise ValueError(f"No request captured for {name}")
    return requests


def compare() -> dict[str, Any]:
    results = {}
    with tempfile.TemporaryDirectory(prefix="magi-ingest-transport-") as root:
        for variant in VARIANTS:
            output = Path(root) / f"{variant}.json"
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "benchmark.longmemeval.verify_ingest_transport",
                    "--variant",
                    variant,
                    "--output",
                    str(output),
                ],
                env={
                    **os.environ,
                    "PYTHONHASHSEED": "0",
                },
                check=True,
                stdout=subprocess.DEVNULL,
            )
            results[variant] = json.loads(output.read_text())
    if any(requests != results["loopback_ingest"] for requests in results.values()):
        raise ValueError("Ingestion requests differ between transports")
    return {
        "synthetic_source_sha256": digest(FIXTURE.encode()),
        "canonical_request_sha256": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.variant:
        with tempfile.TemporaryDirectory(prefix="magi-ingest-capture-") as home:
            os.environ["MAGI_HOME"] = home
            os.environ["MAGI_SECRET_STORE"] = "memory"
            result = asyncio.run(capture(args.variant, Path(home)))
    else:
        result = compare()
    rendered = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    else:
        sys.stdout.write(rendered)


if __name__ == "__main__":
    main()

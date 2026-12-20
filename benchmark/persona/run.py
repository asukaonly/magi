"""Opt-in live comparison using the production preview pipeline, without saving chats."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any

from .suite import PANEL, PROBES, SCENES, SLUGS, check, jobs

# Conservative standard short-context USD per million, ignoring cache discounts.
# Recheck the provider schedules before extending this fixed experiment.
MODELS = {
    "openai": ("gpt-6.2-sol", "api.openai.com", 2.5, 10),
    "grok": ("grok-4.7", "api.x.ai", 2, 6),
    "deepseek": ("deepseek-flash", "api.deepseek.com", 0.30, 1.20),
}


def append(path: Path, record: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


class Budget:
    """Reserve at dispatch, including concurrent jobs. Keep unmatched holds after errors."""

    def __init__(self, path: Path, usd: float) -> None:
        if not math.isfinite(usd) or usd <= 0:
            raise ValueError("A positive finite limit is required")
        self.path = path
        self.limit = usd
        self.spent = 0.0
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                self.spent += json.loads(line)["delta"]
        if not math.isfinite(self.spent) or self.spent < 0:
            raise ValueError("Invalid ledger")

    def charge(self, key: str, amount: float) -> None:
        if not math.isfinite(amount) or self.spent + amount > self.limit:
            raise RuntimeError("Benchmark budget exhausted")
        append(self.path, {"key": key, "delta": amount})
        self.spent += amount


class Meter:
    """Observe the wire limit after reasoning options and count streamed usage."""

    def __init__(self, provider: str, budget: Budget, key: str) -> None:
        self.provider = provider
        self.budget = budget
        self.key = key
        self.held = 0.0
        self.usage: dict[str, int] = {}
        self.fingerprint = ""

    async def reserve(self, request: Any) -> None:
        model, host, price_in, price_out = MODELS[self.provider]
        body = json.loads(request.content)
        limit = (
            body.get("max_output_tokens")
            or body.get("max_completion_tokens")
            or body.get("max_tokens")
        )
        if (
            self.held
            or request.url.host != host
            or request.url.scheme != "https"
            or body.get("model") != model
            or not limit
            or not 0 < limit <= 16384
            or body.get("service_tier", "auto") not in ("auto", "default")
            or body.get("prompt_cache_retention")
            or len(request.content) > 100000
        ):
            raise RuntimeError("Unexpected request or tariff")
        self.fingerprint = hashlib.sha256(request.content).hexdigest()
        amount = ((len(request.content) + 1024) * price_in + limit * price_out) / 1e6
        self.budget.charge(self.key, amount)
        self.held = amount

    def settle(self) -> float:
        prompt = self.usage.get("prompt_tokens", 0)
        # Some providers count reasoning in total tokens but omit it from completion tokens.
        output = max(
            self.usage.get("completion_tokens", 0),
            self.usage.get("total_tokens", 0) - prompt,
        )
        if not self.held or prompt <= 0 or output <= 0:
            raise RuntimeError("Missing reservation or usage")
        _, _, price_in, price_out = MODELS[self.provider]
        cost = (prompt * price_in + output * price_out) / 1e6
        if cost > self.held:
            raise RuntimeError("Provider usage exceeded reservation")
        self.budget.charge(self.key, cost - self.held)
        return cost


@asynccontextmanager
async def observed_bridge(meter: Meter) -> AsyncIterator[Any]:
    """Meter one isolated model request, closing the client on all exits."""
    from magi.config import get_config
    from magi.llm.draft import build_adapter_from_provider
    from magi.llm.provider_bridge import LLMProviderBridge

    provider = meter.provider
    model = MODELS[provider][0]
    settings = get_config().llm
    options = [
        p
        for p in settings.providers.values()
        if p.enabled and p.provider_type.value == provider
    ]
    if len(options) != 1:
        raise ValueError("Expected exactly one enabled provider instance")
    adapter = build_adapter_from_provider(
        options[0], model=model, timeout=settings.timeout
    )
    client = adapter._client
    client.max_retries = 0
    if provider == "grok":
        # Chat Completions omits the accounting chunk unless requested.
        completions = client.chat.completions
        completions.create = partial(
            completions.create, stream_options={"include_usage": True}
        )
    client._client.event_hooks["request"].append(meter.reserve)
    bridge = LLMProviderBridge(adapter)

    class Observed:
        async def chat_response_stream(self, **kwargs: Any) -> AsyncIterator[Any]:
            async for event in bridge.chat_response_stream(**kwargs):
                if event.kind == "usage":
                    meter.usage = event.usage or {}
                yield event

    try:
        yield Observed()
    finally:
        await client.close()


async def sample(
    provider: str,
    slug: str,
    history: list,
    message: str,
    meter: Meter,
    *,
    core_only: bool,
) -> str:
    from magi.api.routers.chat_preview_routes import (
        _build_preview_delivery,
        _resolve_persona_config,
        _stream_preview_text,
    )
    from magi.chat_preview import (
        PreviewMessage,
        PreviewMode,
        build_preview_prompt_package,
        run_preview,
    )
    from magi.personality.loader import Idiolect, Register

    config = _resolve_persona_config(slug, "zh")
    if core_only:
        config.idiolect = Idiolect()
        config.registers = {
            k: (v if k == "crisis" else Register()) for k, v in config.registers.items()
        }
        config.situational_shifts = [
            s for s in config.situational_shifts if s.serious_clamp
        ]
    package = await build_preview_prompt_package(
        persona_config=config, user_message=message
    )
    model = MODELS[provider][0]

    def invoke(*, system_prompt: str, messages: list, model: str) -> AsyncIterator[str]:
        return _stream_preview_text(
            bridge, system_prompt=system_prompt, messages=messages
        )

    async with observed_bridge(meter) as bridge:
        stream = run_preview(
            PreviewMode(seed_slug=slug, core_model=model),
            history=[PreviewMessage(**t) for t in history],
            message=PreviewMessage(role="user", content=message),
            system_prompt=package.system_prompt,
            runtime_world_state=package.runtime_world_state,
            working_context=package.working_context,
            invoke_llm=invoke,
        )
        delivery = await _build_preview_delivery(
            "".join([part async for part in stream])
        )
        return "\n".join(text for text, _ in delivery)


async def run(args: argparse.Namespace) -> None:
    folder = args.output
    folder.mkdir(parents=True, exist_ok=True)
    budget = Budget(folder / "budget.jsonl", args.usd)
    rows = folder / "answers.jsonl"
    saved = {}
    if not args.label.isalnum():
        raise ValueError("Use an alphanumeric experiment label")
    if rows.exists():
        for line in rows.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            saved[row["key"]] = row
    lock = asyncio.Semaphore(args.concurrency)
    stopped = False

    async def conversation(provider: str, index: int, scene: dict, slug: str) -> None:
        nonlocal stopped
        history = []
        for question, answer in scene.get("history", []):
            history.extend(
                [
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ]
            )
        for turn, question in enumerate(scene["turns"], 1):
            key = f"{args.label}/{provider}/{scene['id']}/{index}/{slug}/{turn}"
            async with lock:
                if stopped:
                    return
                if key in saved:
                    if (
                        saved[key]["question"] != question
                        or saved[key].get("core_only", False) != args.core_only
                    ):
                        raise ValueError(
                            "Cannot resume a different experiment under this label"
                        )
                    answer = saved[key]["answer"]
                else:
                    meter = Meter(provider, budget, key)
                    start = time.monotonic()
                    try:
                        answer = await asyncio.wait_for(
                            sample(
                                provider,
                                slug,
                                history,
                                question,
                                meter,
                                core_only=args.core_only,
                            ),
                            timeout=90,
                        )
                        cost = meter.settle()
                        if not answer.strip():
                            raise ValueError("No visible answer")
                    except Exception as exc:  # noqa: BLE001 - fail closed without logging SDK request data
                        stopped = True
                        print(
                            "Stopped",
                            key,
                            type(exc).__name__,
                            getattr(exc, "status_code", ""),
                            type(exc.__cause__).__name__,
                            "reserved",
                            meter.held,
                            meter.usage,
                            flush=True,
                        )
                        return
                    row = {
                        "key": key,
                        "label": args.label,
                        "core_only": args.core_only,
                        "model": MODELS[provider][0],
                        "slug": slug,
                        "scene": scene["id"],
                        "topic": scene["topic"],
                        "question": question,
                        "turn": turn,
                        "repeat": index,
                        "answer": answer,
                        "check": check(scene["id"], turn, answer),
                        "usage": meter.usage,
                        "usd": cost,
                        "request_hash": meter.fingerprint,
                        "seconds": round(time.monotonic() - start, 2),
                    }
                    append(rows, row)
                    saved[key] = row
                    if len(saved) % 24 == 0 or len(saved) <= 3:
                        print(
                            len(saved),
                            key,
                            meter.usage,
                            round(budget.spent, 4),
                            flush=True,
                        )
                history.extend(
                    [
                        {"role": "user", "content": question},
                        {"role": "assistant", "content": answer},
                    ]
                )

    catalog = PANEL if args.panel else SCENES
    scenes = args.scenes or (
        list(PROBES) if args.probes else [s["id"] for s in catalog]
    )
    if len(set(args.providers)) != len(args.providers) or args.concurrency <= 0:
        raise ValueError("Invalid providers or concurrency")
    await asyncio.gather(
        *(
            conversation(p, i, s, slug)
            for i, s, slug in jobs(scenes, args.rounds, tuple(args.personas))
            for p in args.providers
        )
    )
    print("Total records", len(saved), "USD including holds", round(budget.spent, 5))
    if stopped:
        raise SystemExit(1)


if __name__ == "__main__":
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--usd", type=float, required=True)
    parser.add_argument("--providers", nargs="+", choices=list(MODELS), required=True)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--core-only", action="store_true")
    parser.add_argument("--personas", nargs="+", choices=SLUGS, default=SLUGS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--panel", action="store_true")
    mode.add_argument("--probes", action="store_true")
    mode.add_argument("--scenes", nargs="+")
    asyncio.run(run(parser.parse_args()))

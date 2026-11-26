"""Compare frozen passive evidence against an independent OpenClaw memory index."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections import defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch


if TYPE_CHECKING:
    from magi.awareness.source_store import SourceStore
    from magi.memory.embedding.embedding_service import MemoryEmbeddingService
    from magi.memory.unified_store import UnifiedMemoryStore


def note_path(source: str, key: str) -> str:
    # Opaque paths identify originals without leaking answer words into lexical search.
    digest = hashlib.sha256(f"{source}/{key}".encode()).hexdigest()
    return f"memory/{digest}.md"


async def _prepare_stage(
    name: str,
    directory: Path,
    memory: UnifiedMemoryStore,
    sources: SourceStore,
    embedder: MemoryEmbeddingService,
) -> tuple[dict, list]:
    from backend.tests.memory.journeys import test_passive_recall as journey

    suffix = "" if name == "original" else f"_{name}"
    fixture = json.loads((journey.FIXTURES / f"passive_recall{suffix}.json").read_text())
    originals = fixture["observations"] if name == "original" else fixture["events"]
    records = list(
        journey.observations(
            originals,
            fixture.get("noise", {}),
            repeats=15 if name == "original" else 24,
            day_step=5 if name == "original" else 1,
        )
    )
    ids = await journey.sync_sources(directory, memory, sources, records)
    vectors = await memory.l1.get_event_vectors(list(ids.values()))
    assert len(vectors) == len(records), "Missing projected event vectors"
    docs, paths, bodies = [], {}, {}
    for source, key, _, body in records:
        row = await memory.l1.get_active_event(ids[key])
        assert row and body in row["content"]
        paths[key], bodies[key] = note_path(source, key), body
        docs.append(
            {
                "path": paths[key],
                "text": row["content"],
                "timestamp": row["timestamp"],
                "vector": vectors[ids[key]],
            }
        )
    if name == "original":
        cases = [
            (group, case["question"], case["evidence"])
            for group in ("questions", "paraphrases")
            for case in fixture[group]
        ]
    else:
        cases = [
            (group, question, {key: bodies[key]}) for group, question, key in fixture["questions"]
        ]
    queries = {}
    for group, query, _ in cases:
        if group != "recent_window" and query not in queries:
            embedding = await embedder.embed_text(query)
            assert embedding is not None, "Missing query vector"
            queries[query] = embedding.vector
    run = {"corpus": directory.name, "name": name, "documents": docs, "queries": queries}
    gold = [
        (
            group,
            question,
            {paths[key]: answer for key, answer in evidence.items()},
        )
        for group, question, evidence in cases
    ]
    return run, gold


async def prepare(root: Path, model: Path) -> tuple[list, list]:
    # Use the same noise generator, source SDK, sync receipts, model configuration
    # and SQLite vector projection as the native journey. Keep gold out of the peer input.
    from backend.tests.memory.journeys import test_passive_recall as journey

    assert journey.get_local_embedding_registry().get(model.name), "Use an installed managed model"
    config = journey.get_config().model_copy(deep=True)
    config.agent.memory.embedding.mode = journey.EmbeddingMode.LOCAL
    config.agent.memory.embedding.local.model_source = journey.LocalEmbeddingModelSource.MANAGED
    config.agent.memory.embedding.local.managed_model_id = model.name
    runs, gold = [], []
    with (
        patch.object(
            journey.get_runtime_paths(), "managed_embedding_model_dir", return_value=model
        ),
        patch(
            "magi.memory.embedding.embedding_service.get_config",
            return_value=config,
        ),
    ):
        for corpus in ("original", "holdout"):
            directory = root / corpus
            directory.mkdir()
            shared = str(directory / "memory.db")
            await journey.apply_memory_shared_schema(shared)
            embedder = journey.MemoryEmbeddingService(None)
            memory = journey.build_memory_store(
                memory_db_path=shared,
                l1_db_path=str(directory / "l1.db"),
                persist_dir=str(directory / "memory"),
                embedding_service=embedder,
                tuning=journey.MemoryStoreTuning(async_embeddings=False),
            )
            sources = journey.SourceStore(directory / "sources.db")
            await memory.initialize()
            try:
                stages = ("original",) if corpus == "original" else ("holdout", "updates")
                for name in stages:
                    run, answers = await _prepare_stage(name, directory, memory, sources, embedder)
                    runs.append(run)
                    gold.append(answers)
            finally:
                await memory.shutdown()
    return runs, gold


def score(cases: list, hits_by_query: dict) -> dict:
    groups = defaultdict(list)
    for group, query, evidence in cases:
        if group == "recent_window":
            continue  # OpenClaw's built-in search has no structured date-range argument.
        hits = hits_by_query[query]
        ranks = [
            next(
                (
                    rank
                    for rank, hit in enumerate(hits[:5], 1)
                    if hit["path"] == path and answer in hit["snippet"]
                ),
                None,
            )
            for path, answer in evidence.items()
        ]
        groups[group].append(max(ranks) if all(ranks) else None)
    return {
        group: {
            "cases": len(ranks),
            "top1": ranks.count(1),
            "top5": sum(rank is not None for rank in ranks),
            "ranks": ranks,
        }
        for group, ranks in groups.items()
    }


def run(source: Path, model: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="magi-openclaw-recall-") as temp:
        root = Path(temp)
        with (
            redirect_stdout(sys.stderr),
            patch.dict(
                os.environ,
                {"MAGI_HOME": str(root / "magi-home"), "MAGI_SECRET_STORE": "memory"},
            ),
        ):
            runs, gold = asyncio.run(prepare(root, model))
        payload = root / "input.json"
        payload.write_text(json.dumps(runs, ensure_ascii=False))
        output = root / "results.json"
        loader = subprocess.check_output(
            ["node", "-p", "require.resolve('tsx')"],
            cwd=source,
            text=True,
        ).strip()
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(root / "home"),
            "OPENCLAW_STATE_DIR": str(root / "state"),
            "TSX_TSCONFIG_PATH": str(source / "tsconfig.json"),
        }
        subprocess.run(
            [
                "node",
                "--import",
                loader,
                str(Path(__file__).with_suffix(".mjs")),
                str(source),
                str(payload),
                str(output),
            ],
            env=env,
            cwd=root,
            check=True,
        )
        results = json.loads(output.read_text())
        return {
            "magi_revision": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[2], text=True
            ).strip(),
            "openclaw_revision": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=source, text=True
            ).strip(),
            "model": model.name,
            "runs": {
                stage["name"]: {
                    "files": stage["files"],
                    "chunks": stage["chunks"],
                    "groups": score(cases, stage["hits"]),
                    "unsupported_date_windows": sum(
                        group == "recent_window" for group, _, _ in cases
                    ),
                }
                for stage, cases in zip(results, gold, strict=True)
            },
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openclaw-source", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            run(args.openclaw_source.resolve(strict=True), args.model.resolve(strict=True)),
            indent=2,
        )
    )

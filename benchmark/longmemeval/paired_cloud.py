"""Run the frozen LongMemEval pair against a configured cloud provider and real Magi gateways."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import yaml

from benchmark.longmemeval.cloud_meter import CLOUD_API, configured_cloud, isolated_llm_settings, meter
from benchmark.longmemeval.paired_cloud_audit import audit_historical_summaries

if TYPE_CHECKING:
    from benchmark.longmemeval.backend_client import BackendEvalService
    from magi.memory.eval_support.contracts import EvalMemoryWriteRecord

ROOT = Path(__file__).resolve().parents[2]
DIGEST = "ae3f1af042b9ddffc9b32191c07680443df10adc6ab22861f91ac854c49d9a4f"
RUN = "paired-s12"


def save(path: Path, value: object) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.replace(path)


def memory_state(work: Path) -> dict:
    memory = work / "data/data/memory"
    with sqlite3.connect(f"{(memory / 'l1_events.db').as_uri()}?mode=ro", uri=True) as l1:
        counts = {
            "sources": dict(l1.execute("SELECT source,COUNT(*) FROM fact_events GROUP BY source")),
            "namespaces": dict(l1.execute("SELECT user_id,COUNT(*) FROM fact_events GROUP BY user_id")),
            "embedding_states": dict(
                l1.execute("SELECT embedding_status,COUNT(*) FROM l1_event_embedding_state GROUP BY 1")
            ),
            "vectors": l1.execute("SELECT COUNT(*) FROM l1_event_chunk_vectors").fetchone()[0],
            "pending_handoffs": l1.execute("SELECT COUNT(*) FROM l1_cognition_handoffs").fetchone()[0],
        }
    with sqlite3.connect(f"{(memory / 'memory.db').as_uri()}?mode=ro", uri=True) as db:
        counts["l2_jobs"] = dict(db.execute("SELECT status,COUNT(*) FROM l2_projection_jobs GROUP BY status"))
        counts["l2_counts"] = {
            name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            for name in (
                "knowledge_graph",
                "l2_grounded_claims",
                "tom_trait_assertions",
                "episodes",
                "experiences",
            )
        }
        counts["l3_summaries"] = dict(db.execute("SELECT summary_category,COUNT(*) FROM summaries GROUP BY 1"))
        counts["l3_evidence_links"] = db.execute("SELECT COUNT(*) FROM summary_event_links").fetchone()[0]
    return counts


@contextmanager
def service(
    args: argparse.Namespace, work: Path, arm: str, model: str, proxy_url: str, token: str
) -> Iterator[BackendEvalService]:
    from benchmark.longmemeval.backend_client import BackendEvalService

    server = args.server.resolve()
    config = work / "server.json"
    data = work / "data"
    if not config.exists():
        subprocess.run(
            [
                str(server),
                "init",
                "--config",
                str(config),
                "--data-dir",
                str(data),
                "--development-root",
                str(ROOT),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    setup = json.loads(config.read_text())
    if Path(setup["data_dir"]).resolve() != data.resolve():
        raise ValueError("Service data directory must be scoped to this benchmark case")
    product = args.product_root.resolve()
    setup["port"] = port
    setup["worker"].update(
        executable=sys.executable,
        plugin_python=sys.executable,
        args=[str(product / "backend/run_server.py")],
        working_directory=str(product / "backend"),
        python_path=[str(product / part) for part in ("backend/src", "sdk/src", "chat-storage/src")],
    )
    setup["builtin_avatar_dir"] = str(product / "backend/personalities/avatar")
    save(config, setup)
    embed = data / "cache/models/embed/bge-small-zh-v1.5"
    if not embed.exists():
        embed.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(args.embedding.resolve(), embed)
    mem = {
        "embedding": {
            "mode": "local",
            "local": {"model_source": "managed", "managed_model_id": embed.name, "variant": "fp16"},
        }
    }
    for layer in range(1, 5):
        mem[f"l{layer}"] = {
            "enabled": layer == 1 or (arm == "full" and layer < 4),
            "maintenance_enabled": False,
        }
    if args.stage == "ingest":
        # Historical extraction uses the same OpenAI-compatible relay configuration across cases.
        alias = "benchmark-cloud"
        selection = {"provider_id": alias, "model": model}
        llm = {
            "providers": {
                alias: {
                    "provider_type": "custom",
                    "enabled": True,
                    "display_name": "Paired cloud benchmark",
                    "api_format": "openai",
                    "base_url": CLOUD_API,
                    "api_key": token,
                    "custom_models": [model],
                    "custom_default_model": model,
                }
            },
            "selections": {key: selection for key in ("core", "auxiliary", "memory_summarizer")},
            "temperature": 0.0,
        }
    else:
        llm = isolated_llm_settings(
            args.config,
            args.selection,
            args.product_root / "backend/configs/llm_providers.yaml",
            CLOUD_API,
            token,
        )
        limits = llm["selections"]["core"]["limits"]
        save(work / "model-limits.json", {"model": model, **limits})
    settings = {
        "llm": llm,
        "agent": {
            "agent": {"memory": mem},
            "network": {
                "enabled": True,
                "proxy_type": "http",
                "host": "127.0.0.1",
                "port": urlsplit(proxy_url).port,
            },
            "preferences": {"onboarding_completed": True, "ambient_ip_location_enabled": False},
        },
    }
    cfg = data / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    for k, v in settings.items():
        (cfg / (k + ".yaml")).write_text(yaml.safe_dump(v))
    session = secrets.token_urlsafe(32)
    os.environ["MAGI_DESKTOP_SESSION_TOKEN"] = session
    env = dict(os.environ, MAGI_HOME=str(data), MAGI_SECRET_STORE="memory", NO_PROXY="127.0.0.1,localhost")
    url = f"http://127.0.0.1:{port}"
    api = BackendEvalService(url, timeout_seconds=900)
    with (work / "service.log").open("a") as log:
        proc = subprocess.Popen(
            [str(server), "run", "--config", str(config), "--bootstrap-stdin"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        try:
            proc.stdin.write(json.dumps({"session_token": session}) + "\n")
            proc.stdin.flush()
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    ready = api._get_json_sync("/api/ready")
                    if ready.get("data", ready).get("runtime_ready"):
                        break
                except (OSError, RuntimeError):
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError("Isolated gateway failed readiness")
            yield api
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=40)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)


def pending_records(
    work: Path, records: Sequence[EvalMemoryWriteRecord], namespace: str
) -> Sequence[EvalMemoryWriteRecord]:
    # A case may restart after committing some batches. Verify every stored turn before resuming.
    source_db = work / "data/data/memory/l1_events.db"
    expected = {r.turn_id: r for r in records}
    present: set[str] = set()
    if not source_db.is_file():
        return records
    with sqlite3.connect(f"{source_db.as_uri()}?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT turn_id,user_id,session_id,content,timestamp,event_type,source FROM fact_events"
        )
        for turn, user, session, content, timestamp, role, source in rows:
            original = expected.get(turn)
            if (
                not original
                or turn in present
                or user != namespace
                or source != "chat"
                or session != original.session_id
                or content not in (original.content, original.content.strip())
                or abs(timestamp - original.timestamp) > 1e-6
                or role != {"assistant": "AIResponse", "user": "UserMessage"}[original.role]
            ):
                raise RuntimeError("A stored row does not match the frozen case")
            present.add(turn)
    return [r for r in records if r.turn_id not in present]


def physical_vector_count(work: Path) -> int:
    import sqlite_vec

    path = work / "data/data/memory/l1_events.db"
    with sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True) as db:
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        profile = db.execute("SELECT provider_name,model_name,embedding_dim FROM embedding_profiles").fetchall()
        if ("local", "bge-small-zh-v1.5", 512) not in profile:
            raise RuntimeError("Expected the frozen local embedding model")
        count = 0
        for (name,) in db.execute("SELECT DISTINCT vec_table FROM l1_event_chunk_vectors"):
            if not re.fullmatch(r"l1_event_vec_[a-z0-9]+", name):
                raise ValueError("Unexpected vector table")
            count += db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        return count


async def ingest(api: BackendEvalService, work: Path, row: dict[str, Any], namespace: str, arm: str) -> None:
    from benchmark.longmemeval.adapter import adapt_longmemeval_entry
    from benchmark.longmemeval.replay_dataset import is_background_idle, is_l2_pipeline_idle

    entry = adapt_longmemeval_entry(row, namespace=namespace)
    records = entry.replay_records
    missing = pending_records(work, records, namespace)
    for i in range(0, len(missing), 32):
        batch = missing[i : i + 32]
        result = await api.write_records(namespace=namespace, records=batch)
        if result["written"] != len(batch):
            raise RuntimeError("Gateway reported a partial batch")
    await api.finalize_replay(generate_summaries=False, drain_l2_edge_embeddings=False)
    while True:
        stats = await api.get_l2_pipeline_stats()
        state = memory_state(work)
        save(work / "pending.json", state)
        jobs = state["l2_jobs"]
        active = any(jobs.get(k) for k in ("running", "queued", "pending"))
        if is_l2_pipeline_idle(stats) and not active and (arm == "l1" or not state["pending_handoffs"]):
            break
        if jobs.get("pending") and not jobs.get("running") and not jobs.get("queued"):
            await api.finalize_replay(generate_summaries=False, drain_l2_edge_embeddings=False)
        await asyncio.sleep(3)
    cutoff = max(r.timestamp for r in records) + 1
    if arm == "full":
        summaries = await api.finalize_replay(
            summary_as_of=cutoff,
            generate_summaries=True,
            flush_l2_projection_jobs=False,
            drain_l2_edge_embeddings=True,
        )
        for item in summaries["summaries"].values():
            if item is not None and abs(float(item["period_end"]) - cutoff) > 0.001:
                raise RuntimeError("Summary window differs from the replay cutoff")
        if set(summaries["summaries"]) != {"hour", "day", "week", "month"}:
            raise RuntimeError("Missing historical summary attempts")
    while not is_background_idle(await api.get_background_pending()):
        await asyncio.sleep(2)
    actual = memory_state(work)
    actual["physical_vectors"] = physical_vector_count(work)
    if actual["physical_vectors"] != actual["vectors"]:
        raise RuntimeError("Vector manifest and physical vector count differ")
    if arm == "full" and actual["l3_summaries"] and not actual["l3_evidence_links"]:
        raise RuntimeError("Historical summaries have no source events")
    if actual["namespaces"] != {namespace: len(records)} or actual["sources"] != {"chat": len(records)}:
        raise RuntimeError("Source corpus does not match the frozen scoped history")
    expected_ready = sum(bool(r.content.strip()) for r in records)
    if actual["embedding_states"].get(3, 0) != expected_ready or actual["vectors"] <= 0:
        raise RuntimeError("Chat vector ingestion incomplete")
    save(
        work / "ingest.json",
        {
            "question_id": row["question_id"],
            "status": "complete",
            "arm": arm,
            "namespace": namespace,
            "summary_as_of": cutoff,
            **actual,
        },
    )


async def verify_summaries(api: BackendEvalService, work: Path, namespace: str) -> None:
    cutoff = json.loads((work / "ingest.json").read_text())["summary_as_of"]
    windows = audit_historical_summaries(work, cutoff, namespace)
    retry = [
        period
        for period, info in windows.items()
        if info["state"] in ("missing_with_sources", "source_mismatch")
    ]
    if retry:
        await api.finalize_replay(
            period_types=retry,
            summary_as_of=cutoff,
            generate_summaries=True,
            flush_l2_projection_jobs=False,
            drain_l2_edge_embeddings=False,
        )
        windows = audit_historical_summaries(work, cutoff, namespace)
    save(work / "historical-windows.json", {"namespace": namespace, "retried": retry, "windows": windows})


async def query(
    api: BackendEvalService,
    work: Path,
    row: dict[str, Any],
    namespace: str,
    model: str,
    stage: str,
    revision: str,
) -> None:
    from benchmark.longmemeval.query_dataset import query_longmemeval_rows

    result = await query_longmemeval_rows(
        rows=[row],
        eval_service=api,
        output_root=work / (stage + "-trace"),
        run_id=RUN,
        answer_with_llm=True,
        mode="auto",
        top_k=5,
    )
    trace = json.loads(result.predictions_with_trace_path.read_text())
    states = trace["answer_trace"] or {}
    passed = (
        bool(trace["model_answer"])
        and not trace["trace"].get("skipped")
        and states.get("answer_source") == "llm"
    )
    if trace["trace"].get("egress_privacy", {}).get("is_local_provider") is not False:
        raise RuntimeError("Measured retrieval did not apply the cloud egress policy")
    if passed:
        limits = json.loads((work / "model-limits.json").read_text())
        budget = states.get("window_budget", {})
        if (
            budget.get("uses_fallback") is not False
            or budget["context_window"] != limits["context_window"]
            or not 0 < budget["max_tokens"] <= limits["max_output_tokens"]
        ):
            raise RuntimeError("Measured answer window differs from the configured cloud model")
    if passed and states.get("model") != model:
        raise RuntimeError("Provider identity differs from the frozen model")
    if any(t.rpartition(":turn-")[0] not in row["haystack_session_ids"] for t in trace["retrieved_turn_ids"]):
        raise RuntimeError("Foreign turn in retrieved evidence")
    with sqlite3.connect(f"{(work / 'data/data/memory/l1_events.db').as_uri()}?mode=ro", uri=True) as db:
        for event_id in trace["retrieved_event_ids"]:
            if db.execute("SELECT user_id FROM fact_events WHERE event_id=?", (event_id,)).fetchone() != (
                namespace,
            ):
                raise RuntimeError("Retrieved event came from another namespace")
    save(
        work / (stage + ".json"),
        dict(trace, status="complete" if passed else "failed", product_revision=revision),
    )


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument(
        "--embedding", type=Path, default=Path.home() / ".magi/cache/models/embed/bge-small-zh-v1.5"
    )
    parser.add_argument("--config", type=Path, default=Path.home() / ".magi/config/llm.yaml")
    parser.add_argument("--server", type=Path, default=ROOT / "target/debug/magi-server")
    parser.add_argument(
        "--product-root", type=Path, default=ROOT, help="Pinned product checkout used by the gateway worker"
    )
    parser.add_argument("--selection", default="auxiliary")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--arm", choices=["l1", "full"], required=True)
    parser.add_argument("--stage", choices=["ingest", "probe", "query"], required=True)
    parser.add_argument("--case")
    args = parser.parse_args()
    data = args.dataset.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Expected the frozen, public twelve-question sample")
    rows = json.loads(data)
    if not args.case:

        def launch(row: dict[str, Any]) -> None:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "benchmark.longmemeval.paired_cloud",
                    *sys.argv[1:],
                    "--case",
                    row["question_id"],
                ],
                check=True,
            )

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(launch, rows))
        return
    row = next(row for row in rows if row["question_id"] == args.case)
    work = args.work.resolve() / "out" / args.arm / args.case
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(work / "case-lock.db", timeout=900)) as lease:
        lease.execute("BEGIN IMMEDIATE")
        run_case(args, row, work)


def run_case(args: argparse.Namespace, row: dict[str, Any], work: Path) -> None:
    if not args.embedding.is_dir():
        raise ValueError("Expected the local BGE model directory")
    revision = subprocess.check_output(
        ["git", "-C", str(args.product_root), "rev-parse", "HEAD"], text=True
    ).strip()
    output = work / (args.stage + ".json")
    if output.is_file():
        previous = json.loads(output.read_text())
        if args.stage == "query" and previous.get("product_revision") != revision:
            raise RuntimeError("Existing formal prediction was produced by a different product revision")
        if args.stage in {"probe", "query"} and (
            previous.get("trace", {}).get("egress_privacy", {}).get("is_local_provider") is not False
        ):
            raise RuntimeError("Existing prediction did not apply the cloud egress policy")
        print(args.arm, args.case, args.stage, "already recorded", flush=True)
        return
    if args.stage in {"query", "probe"} and not (work / "ingest.json").is_file():
        raise RuntimeError("Replay and measure this case before querying")
    upstream, secret, model = configured_cloud(args.config, args.selection)
    os.environ["MAGI_HOME"] = str(work / "client")
    from benchmark.longmemeval.adapter import adapt_longmemeval_entry, longmemeval_namespace

    namespace = longmemeval_namespace(benchmark_name="longmemeval", run_id=RUN, question_id=args.case)
    # Verify any checkpoint before the service can resume queued cloud work.
    missing = pending_records(work, adapt_longmemeval_entry(row, namespace=namespace).replay_records, namespace)
    if args.stage != "ingest":
        recorded = json.loads((work / "ingest.json").read_text())
        if missing or physical_vector_count(work) != recorded["vectors"]:
            raise RuntimeError("Measured source corpus or vector index changed since ingestion")
    print(args.arm, args.case, args.stage, model, revision, flush=True)
    if args.stage == "query" and args.arm == "full" and not (work / "historical-windows.json").exists():
        cutoff = json.loads((work / "ingest.json").read_text())["summary_as_of"]
        windows = audit_historical_summaries(work, cutoff, namespace)
        if all(part["state"] in ("linked", "no_source_events") for part in windows.values()):
            save(work / "historical-windows.json", {"namespace": namespace, "retried": [], "windows": windows})
        else:
            with meter(upstream, secret, model, work, "ingest") as (url, token):
                with service(args, work, args.arm, model, url, token) as api:
                    asyncio.run(verify_summaries(api, work, namespace))
    with meter(upstream, secret, model, work, args.stage) as (url, token):
        with service(args, work, args.arm, model, url, token) as api:
            if args.stage == "ingest":
                asyncio.run(ingest(api, work, row, namespace, args.arm))
            else:
                asyncio.run(query(api, work, row, namespace, model, args.stage, revision))


if __name__ == "__main__":
    main()

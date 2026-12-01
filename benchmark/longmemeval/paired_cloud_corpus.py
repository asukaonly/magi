"""Export source, physical vector and historical-window checks for a frozen paired run."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import numpy as np
import sqlite_vec

from benchmark.longmemeval.paired_cloud import DIGEST, RUN, pending_records, save
from benchmark.longmemeval.paired_cloud_audit import audit_historical_summaries


def source_and_vectors(work: Path, namespace: str) -> tuple[dict, dict, dict[str, str]]:
    path = work / "data/data/memory/l1_events.db"
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
        rows = list(
            db.execute(
                """SELECT turn_id,session_id,content,timestamp,event_type,event_id FROM fact_events
               WHERE user_id=? AND source='chat' AND deleted_at IS NULL ORDER BY turn_id""",
                (namespace,),
            )
        )
        source_hash = hashlib.sha256(
            json.dumps([r[:-1] for r in rows], ensure_ascii=False).encode()
        ).hexdigest()
        profile = db.execute(
            "SELECT DISTINCT provider_name,model_name,embedding_dim FROM embedding_profiles"
        ).fetchall()
        if profile != [("local", "bge-small-zh-v1.5", 512)]:
            raise ValueError("Unexpected embedding profile")
        vectors: dict[tuple[str, int], tuple[str, bytes]] = {}
        physical_rows = 0
        for (table,) in db.execute("SELECT DISTINCT vec_table FROM l1_event_chunk_vectors"):
            if not re.fullmatch(r"l1_event_vec_[a-z0-9]+", table):
                raise ValueError("Invalid vector table")
            physical_rows += db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for turn, index, text, vector in db.execute(
                f"""SELECT f.turn_id,c.chunk_index,c.chunk_text,v.embedding
                    FROM fact_events f JOIN l1_event_chunks c USING(event_id)
                    JOIN l1_event_chunk_vectors m USING(chunk_id) JOIN {table} v ON v.rowid=m.vec_rowid
                    WHERE m.vec_table=? AND f.user_id=? AND v.user_id=?""",
                (table, namespace, namespace),
            ):
                key = (turn, index)
                if key in vectors or len(vector) != 512 * 4:
                    raise ValueError("Duplicate chunk or incompatible physical vector")
                vectors[key] = (text, vector)
        registered = db.execute("SELECT COUNT(*) FROM l1_event_chunk_vectors").fetchone()[0]
        if len(vectors) != physical_rows or physical_rows != registered or not physical_rows:
            raise ValueError("Physical vectors cannot be matched one to one to this namespace")
    digest = hashlib.sha256()
    for key in sorted(vectors):
        digest.update(json.dumps(key).encode())
        digest.update(vectors[key][1])
    return (
        {
            "turns": len(rows),
            "sessions": len({r[1] for r in rows}),
            "source_sha256": source_hash,
            "vectors": physical_rows,
            "vector_sha256": digest.hexdigest(),
        },
        vectors,
        {r[-1]: r[0] for r in rows},
    )


def compare_vectors(left: dict, right: dict) -> dict[str, Any]:
    if left.keys() != right.keys() or any(left[key][0] != right[key][0] for key in left):
        raise ValueError("Paired chunk identities or texts differ")
    keys = sorted(left)
    a, b = (
        np.stack([np.frombuffer(arm[key][1], dtype="<f4") for key in keys]).astype(np.float64)
        for arm in (left, right)
    )
    if not (np.isfinite(a).all() and np.isfinite(b).all()):
        raise ValueError("Non-finite physical embedding")
    norm = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
    if not norm.all():
        raise ValueError("Zero-norm physical embedding")
    return {
        "matched_chunks": len(keys),
        "byte_identical_vectors": sum(left[k][1] == right[k][1] for k in keys),
        "max_absolute_difference": float(np.abs(a - b).max()),
        "min_cosine_similarity": float(np.clip(np.einsum("ij,ij->i", a, b) / norm, -1, 1).min()),
    }


def case_audit(work: Path, row: dict[str, Any]) -> dict[str, Any]:
    from benchmark.longmemeval.adapter import adapt_longmemeval_entry, dataset_row_sha256, longmemeval_namespace

    qid = row["question_id"]
    namespace = longmemeval_namespace(benchmark_name="longmemeval", run_id=RUN, question_id=qid)
    entry = adapt_longmemeval_entry(row, namespace=namespace)
    states, vector_sets = {}, {}
    for arm in ("l1", "full"):
        case = work / "out" / arm / qid
        if not (case / "ingest.json").is_file() or pending_records(case, entry.replay_records, namespace):
            raise RuntimeError(f"Incomplete or invalid corpus for {arm}/{qid}")
        states[arm], vector_sets[arm], event_turns = source_and_vectors(case, namespace)
    if states["l1"]["source_sha256"] != states["full"]["source_sha256"]:
        raise ValueError("Stored source content differs between arms")

    cutoff = max(r.timestamp for r in entry.replay_records) + 1.0
    full = work / "out/full" / qid
    windows = audit_historical_summaries(full, cutoff, namespace)
    attempts = json.loads((full / "historical-windows.json").read_text())
    for period, window in windows.items():
        window["retried"] = period in attempts["retried"]
        for summary in window["summaries"]:
            turns = [event_turns[e] for e in summary["same_namespace_event_ids"]]
            summary["public_turn_ids"] = entry.scoring_ids([], turns)["retrieved_turn_ids"]
    return {
        "question_id": qid,
        "dataset_row_sha256": dataset_row_sha256(row),
        "arms": states,
        "paired_vector_comparison": compare_vectors(vector_sets["l1"], vector_sets["full"]),
        "historical_windows": windows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = args.dataset.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Expected the frozen public sample")
    work = args.work.resolve()
    os.environ["MAGI_HOME"] = str(work / "audit-client")
    cases = [case_audit(work, row) for row in json.loads(data)]
    save(
        args.output,
        {
            "dataset_sha256": DIGEST,
            "embedding_model": "bge-small-zh-v1.5",
            "precision": "fp16",
            "stored_vector_type": "float32",
            "dimension": 512,
            "cases": cases,
        },
    )


if __name__ == "__main__":
    main()

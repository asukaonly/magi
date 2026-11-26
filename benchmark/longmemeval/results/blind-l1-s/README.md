# LongMemEval S, retained conversation retrieval

A local run on November 26, 2026 returned candidates for all 12 questions. Eight questions had at least one annotated answer-bearing turn in the first five original records. Six contained **all** their annotated turns. Neither assistant-history question nor either preference question retrieved an annotated turn in this run.

| Question type | Questions | Correct session, first record | Correct session, first five | Any annotated turn, first five | All annotated turns, first five |
| --- | --- | ---: | ---: | ---: | ---: |
| Knowledge update | 07741c45, b6019101 | 2 | 2 | 2 | 2 |
| Multi-session | 720133ac, gpt4_7fce9456 | 2 | 2 | 2 | 0 |
| Single-session assistant | c4f10528, 1d4da289 | 0 | 1 | 0 | 0 |
| Single-session preference | 54026fce, 06878be2 | 0 | 0 | 0 | 0 |
| Single-session user | 58bf7951, c8c3f81d | 2 | 2 | 2 | 2 |
| Temporal reasoning | gpt4_d31cdae3, gpt4_4edbafa2 | 2 | 2 | 2 | 2 |
| **Total** | **12** | **8** | **9** | **8** | **6** |

An earlier run over the same questions found an annotated turn for one additional preference question (`06878be2`). Both runs found all supporting turns for the same six questions. The table uses the independent run that started with an empty database and invoked the replay and query scripts below.

## Protocol

The run used Magi's authenticated Rust gateway, Python worker, original-event ingestion and hybrid retrieval. SQLite held all 5,949 turns from 585 sessions. Embeddings and L2, L3 and L4 derivation were disabled. The shared correction ledger remained available. The configured core and auxiliary provider was a dedicated local Ollama endpoint running `llama3:latest` (8B Q4_0, digest prefix `365c0bd3c000`). The query used auto intent, a five-hit request and the production prompts. The service can expand results with related evidence. The scorer takes the first five distinct original turns **before** computing session coverage. No answer generation or judge was used.

In the fresh run the local provider received 13 HTTP requests during the 12 queries. Twelve successful responses reported 34,662 input tokens and 3,142 output tokens for retrieval intent. The remaining request ended with HTTP 499 and its token usage is unknown. At the gateway-facing Python handler the median query took 5.39 seconds. The nearest-rank 95th percentile was 21.39 seconds, the slowest of these 12 queries. These timings cover retrieval on this machine and exclude replay and answer generation.

Selection was frozen before scoring. For each of the six question types, eligible rows had at least one answer session and a question ID without the abstention suffix. The two lowest SHA-256 hashes of the question IDs were selected in each type. Every selected session and distraction was replayed. The adapter used opaque session and turn identifiers during retrieval. The scorer restored dataset identifiers afterward. Sampling excludes abstention and serves as a diagnosis of retrieval. The historical 500-question QA result used a different version, configuration and metric.

Before commit `04b4893ac`, the same configuration returned zero candidates for all twelve questions. The service log recorded that correction governance was unavailable. The fix reads the persisted correction ledger with L2 disabled. This permits eligible records and still suppresses superseded facts.

## Reproduce

Use the public `longmemeval_s_cleaned.json` (SHA-256 `0a2383ab4ba1e6578fddc00e37c51bd5f46310389c4b1f6511a10cfe1ba73c28`). Set `LONGMEM_DATA` to that file and start an isolated service as described in the [benchmark runbook](../../RUNBOOK.md). Set the memory embedding mode to `off`, disable L2, L3 and L4, configure the local provider above, and wait for `runtime_ready` at the authenticated `/api/ready` endpoint.

```sh
export LONGMEM_RUN=blind-l1-s
export LONGMEM_OUT="$(mktemp -d)"
python - <<'PY'
import hashlib, json, os
from pathlib import Path
rows = json.loads(Path(os.environ["LONGMEM_DATA"]).read_bytes())
selected = []
for category in sorted({row["question_type"] for row in rows}):
    eligible = [row for row in rows if row["question_type"] == category
                and row["answer_session_ids"] and not row["question_id"].endswith("_abs")]
    selected.extend(sorted(eligible, key=lambda row: hashlib.sha256(row["question_id"].encode()).digest())[:2])
(Path(os.environ["LONGMEM_OUT"]) / "sample.json").write_text(json.dumps(selected))
PY
python benchmark/longmemeval/replay_dataset.py --dataset "$LONGMEM_OUT/sample.json" \
  --run-id "$LONGMEM_RUN" --output-root "$LONGMEM_OUT" --backend-url "$MAGI_BACKEND"
python benchmark/longmemeval/query_dataset.py --dataset "$LONGMEM_OUT/sample.json" \
  --run-id "$LONGMEM_RUN" --output-root "$LONGMEM_OUT" --backend-url "$MAGI_BACKEND" --top-k 5
```

Count each question once for each measure. A session hit means at least one of the ranked turns belongs to an answer session. The annotated-turn measures compare the ranked turn IDs with the dataset's `has_answer` flags.

```sh
python - <<'PY'
import json, os
from pathlib import Path
out = Path(os.environ["LONGMEM_OUT"])
rows = {row["question_id"]: row for row in json.loads((out / "sample.json").read_text())}
trace = out / "longmemeval" / os.environ["LONGMEM_RUN"] / "predictions_with_trace.jsonl"
scores = []
for line in trace.read_text().splitlines():
    result = json.loads(line)
    row = rows[result["question_id"]]
    assert not result["trace"].get("skipped")
    turns = result["retrieved_turn_ids"][:5]
    sessions = [turn.rsplit(":turn-", 1)[0] for turn in turns]
    expected = set(row["answer_session_ids"])
    annotated = {f"{session}:turn-{i}" for session, history in
                 zip(row["haystack_session_ids"], row["haystack_sessions"], strict=True)
                 for i, turn in enumerate(history, 1) if turn.get("has_answer")}
    assert annotated
    scores.append((bool(expected.intersection(sessions[:1])), bool(expected.intersection(sessions)),
                   bool(annotated.intersection(turns)), annotated.issubset(turns)))
assert len(scores) == len(rows) == 12
print("session@1, session@5, any turn@5, all turns@5:", *map(sum, zip(*scores)))
PY
```

# LongMemEval

This directory contains the Magi-specific adapter and runner code for LongMemEval.

The frozen cloud comparison scored L1 at 9/12 and L1+L2+L3 at 10/12. The one changed answer used L1 evidence in both arms. The report includes per-case traces, cloud-policy checks, source and vector audits, and a metered usage ledger. [Twelve paired cloud questions](results/paired-s12-cloud/README.md)

The December 2026 pilot measured final answers on 12 frozen LongMemEval-S questions with L1 and repeated the first question with L2 and L3 enabled. It records answer accuracy, original evidence ranks, prompt truncation, latency and model usage. [Paired question and 12-question baseline](results/paired-s12-pilot/README.md)

In a 12-question blind retrieval sample, the first five original records contained at least one annotated answer turn for eight questions and every annotated turn for six. A repeat over the same questions differed on one preference. The run used retained conversations with local inference. [Per-category results, configuration and reproduction](results/blind-l1-s/README.md)

Quick ops guide:

- See [RUNBOOK.md](./RUNBOOK.md) for the backend-service workflow from startup to replay/query commands.

One-shot runner:

```bash
python benchmark/longmemeval/run_all.py \
  --dataset /absolute/path/to/longmemeval_oracle.json \
  --output-root benchmark/outputs
```

This fixed-flow runner uses:

- backend URL: auto-discovered from `~/.magi/runtime/gateway.port` when the headless gateway CLI is running, or set explicitly with `--backend-url`
- gateway credential: the non-empty `MAGI_DESKTOP_SESSION_TOKEN` value shared with the headless gateway CLI
- run id: local time formatted as `YYYY-MM-DD HH:MM:SS`
- LongMemEval root: set `LONGMEMEVAL_ROOT` to your local LongMemEval checkout for portable runs

The desktop app keeps its session credential private, so its port file alone is
not enough for an external benchmark process. Follow
[RUNBOOK.md](./RUNBOOK.md) to start the authenticated headless runtime.

Responsibilities:

- load LongMemEval dataset rows
- convert them into benchmark-agnostic replay records and memory queries
- run those records through `backend/src/magi/memory/eval_support/`
- export predictions and retrieval traces

Replay uses opaque question namespaces and session identifiers. The adapter keeps
gold answers, answer-bearing turn flags, and original session names on the
scoring side. Ranked session and turn IDs are translated back to dataset IDs
for the offline scorer. Model-facing prompts and raw runtime traces retain the
opaque IDs. Replay the dataset into a fresh run before querying it with this
adapter. Existing published prediction files can still be scored directly.

Replayed user and assistant turns use the production chat source and retain
their original author roles. The isolated user and session IDs scope retrieval.
L2 applies its chat extraction policy to user statements and treats assistant
replies as assistant-authored evidence.

Phase 1 scope:

- replay LongMemEval history into isolated benchmark namespaces
- query memory directly without chat/personality integration
- write `predictions.jsonl` and `predictions_with_trace.jsonl`
- compute local retrieval metrics with `report.py`

Current answer synthesis:

- `predictions.jsonl` is produced deterministically from top retrieval hits
- it does not use `ChatTaskAgent` or persona prompts
- if no retrieval hit is available, the runner falls back to `"unknown"`

Out of scope for this directory:

- changes to Magi runtime memory behavior
- chat-integrated evaluation

Replay-only flow:

```bash
python benchmark/longmemeval/replay_dataset.py \
  --dataset data/longmemeval_oracle.json \
  --output-root benchmark/outputs \
  --run-id oracle-replay \
  --limit 10
```

This writes `replay_manifest.jsonl` under `benchmark/outputs/longmemeval/<run-id>/`.
It also writes `post_replay.json`, triggers temporal L3 summaries for `hour/day/week/month`, and prints current L2 pipeline stats to the console.
During replay it prints per-question L1 write progress in the form `[L1 replay] current/total ...`.
Replay and query use the running gateway. Use `--backend-url` to select a specific isolated instance.

Query-only flow:

```bash
python benchmark/longmemeval/query_dataset.py \
  --dataset data/longmemeval_oracle.json \
  --output-root benchmark/outputs \
  --run-id oracle-replay \
  --limit 10
```

Use the same service data directory and run ID as replay. Query writes the following files under `benchmark/outputs/longmemeval/<run-id>/`:

- `predictions.jsonl`
- `predictions_with_trace.jsonl`
- `summary.json`

During query replay it prints per-question query progress in the form `[Query replay] current/total ...`.

Backend-service flow:

```bash
python benchmark/longmemeval/replay_dataset.py \
  --dataset data/longmemeval_oracle.json \
  --output-root benchmark/outputs \
  --run-id oracle-backend \
  --backend-url http://127.0.0.1:19080

python benchmark/longmemeval/query_dataset.py \
  --dataset data/longmemeval_oracle.json \
  --output-root benchmark/outputs \
  --run-id oracle-backend \
  --backend-url http://127.0.0.1:19080
```

This mode reuses the memory runtime already initialized by the backend service, including its provider and LLM configuration.
The `--backend-url` value should point at the Magi gateway HTTP address. In the current architecture `backend/run_server.py`
starts an IPC worker only; it is not the benchmark HTTP entrypoint.
Set `MAGI_DESKTOP_SESSION_TOKEN` to the same temporary value used when starting
`benchmark/run_service.py`; all benchmark GET and POST requests send it in the gateway
authentication header.

Official QA scoring wrapper:

```bash
python benchmark/longmemeval/evaluate_official.py \
  --longmemeval-root /absolute/path/to/LongMemEval \
  --dataset data/longmemeval_oracle.json \
  --output-root benchmark/outputs \
  --run-id oracle-backend \
  --judge-model gpt-4o
```

This reads the current run's `predictions.jsonl`, calls LongMemEval's official `evaluate_qa.py`, and writes `official_eval_summary.json` next to the benchmark outputs.

Wrong-answer analysis:

```bash
python benchmark/longmemeval/error_report.py \
  --dataset /absolute/path/to/longmemeval_s_cleaned.json \
  --output-root /absolute/path/to/LongMemEval/outputs \
  --run-id 0402-15-16-test \
  --judge-model zen-gpt-4o
```

This reads the run's `predictions_with_trace.jsonl` and official `predictions.jsonl.eval-results-<judge-model>`,
then writes:

- `error_report.csv`
- `error_report.jsonl`
- `error_report_summary.json`

The report buckets wrong answers into retrieval misses, same-session bundle misses, and synthesis/judge misses using
the same local bundle-window heuristic as the current evaluation query path.

### Blind paired answer review

Replay the same frozen questions on two isolated services at the same Magi
revision. Configure the same core and auxiliary model revisions in both, keep
`--mode` identical, and query each with `--top-k 5 --answer-with-llm`.
The gateway generates each answer from its own retrieved context. Its prompt
can include evidence bundles, temporal summaries, L2 context and eligible L3
reflections in addition to the original turns. Each L3 reflection must have
visible, permitted originals within the evaluated namespace. The answer trace
counts the reflections supplied after retrieval filtering and budgeting. The
adapter sends opaque session and turn IDs during
retrieval and exposes the annotated answers only on the scoring side.

From the repository root, prepare the blind review in a new directory:

```sh
python -m benchmark.longmemeval.compare_answers prepare \
  --dataset sample.json --baseline baseline/predictions_with_trace.jsonl \
  --candidate candidate/predictions_with_trace.jsonl --out paired-review
```

Give the reviewer only `paired-review/review.jsonl`. Grade each shuffled answer
on whether it answers the question accurately and completely against its
reference, accepting equivalent wording. Set only `correct` to `true` or
`false`. Keep `key.json` private until every answer has been graded.

```sh
python -m benchmark.longmemeval.compare_answers score \
  --review paired-review/review.jsonl --key paired-review/key.json
```

The report gives correct-answer counts and original-turn evidence hits
separately. Median and nearest-rank P95 cover the full retrieval and answer
request, including retries. To include recorded query costs in tokens, pass
`--baseline-usage` and `--candidate-usage` with their respective Magi usage
database paths at preparation. For one database per question, supply the two
arm directories instead. Each contains `<question_id>/data/runtime/llm_usage.db`.
Use the same clock for the benchmark client and
both services, run one question at a time on each isolated instance, and wait
for usage writes to finish first. Token totals count measured retrieval and
answer calls within those request windows. The report shows the number of
calls with usage and leaves usage unmeasured if no databases were supplied.
Replay and background derivation costs are outside these query totals.

## Paired cloud usage

Read the relay ledgers from a paired run with
`.venv/bin/python -m benchmark.longmemeval.cloud_usage /path/to/run/out`.
The command emits JSON on stdout. Python callers can use
`benchmark.longmemeval.cloud_usage.summarize_usage(Path("run/out"))`.

Each recorded request, including a failed request or retry, belongs to one arm
and one stage. Ingest and query totals exclude separately reported probe stages.
Completed L1 preprocessing may legitimately record zero cloud calls. Reasoning
tokens are a subset of output tokens. Cache reads and writes are subsets of
input tokens, and 12-hour writes are a subset of cache writes.

Costs use the checked-in OpenAI catalog and default service tier for each request.
The output records the catalog hash and lists the ledger location of missing or
unpriceable usage. Incomplete groups have a null `estimated_usd` and a separate
`known_estimated_usd` subtotal. This is an estimate of recorded requests at
list prices. In-progress runs can grow after a report is read.

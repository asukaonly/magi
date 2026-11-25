# Benchmark Workspace

`benchmark/` contains dataset-specific adapters, runners, and reporting code for evaluation work.

This directory is intentionally separate from `backend/src/magi/`:

- runtime code stays benchmark-agnostic
- dataset parsing stays outside the product runtime
- benchmark outputs and helper scripts live here

Current benchmark targets:

- `longmemeval/`
- `locomo/`

Conventions:

- benchmark-specific parsing, replay policy, and reporting stay here
- product/runtime code stays under `backend/src/magi/`
- outputs are written under `benchmark/outputs/` or a caller-provided output root
- Phase 1 benchmarks should prefer subsystem evaluation over full chat rendering when the goal is to isolate one capability

## Passive source recall

This offline journey sends 57 synthetic observations through SDK source outputs, the host's revision receipts and SQLite memory ingestion. The fixture sets timestamps 2–105 days in the past and ingests all observations in one run. The corpus includes 12 distinct records and 45 recurring distractions across browser history, calendar and photos. The [fixture](../backend/tests/memory/journeys/fixtures/passive_recall.json) contains the questions, source IDs and answer-bearing text.

Each question goes verbatim to the chat runtime's `memory_query` tool, with five results and the default retrieval policy. A question succeeds when the top five contain **every** expected original event, including both sources for the workshop question. Each expected tool hit must carry the answer text and the correct connection, source, object, version and event ID. The comparison uses the same principal, question and records with active L1 BM25.

| Questions | Memory tool | BM25 |
| --- | ---: | ---: |
| Named subjects, including one two-source question | 7/7 | 7/7 |
| Paraphrases with little word overlap | 0/2 | 0/2 |

A separate lifecycle check moves the 105-day-old ferry guide through default 90-day retention. The tool returns the original boarding location and its source version when given the time window or the event reference. The same question without a date missed the top five among recent ferry-related distractions. The current backstop skips a cold search when it already has enough recent hits. Active L1 BM25 no longer contains that original. After forgetting it and reopening the stores, the tool withholds the deleted guide and still opens an unrelated calendar item.

Reproduce from a checkout with backend test dependencies installed. The first test prints the measured results on a line beginning with `PASSIVE_RECALL`. The second covers corrections via the public API, chat prompt assembly, forgetting and restart using a scripted model transport.

```sh
python -m pytest -qs \
  backend/tests/memory/journeys/test_passive_recall.py \
  backend/tests/memory/journeys/test_chinese_memory_journey.py::test_chinese_memory_journey
```

The passive journey uses no external provider, vector model or real accounts. One local run ingested 57 events in 1.74 seconds. Across the nine questions, median tool latency was 131 ms and median result size was 11,996 UTF-8 bytes of compact JSON. These are small-fixture measurements. Production chat latency, model-selected tool calls, answer quality, tokens and provider fees require a separate model run. Both retrieval methods use the same local lexical evidence. A same-data comparison with another product and an updated LongMemEval run remain open.

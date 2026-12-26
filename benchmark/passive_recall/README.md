# Passive recall comparison with OpenClaw

Magi and OpenClaw each recovered 6 of 8 historical originals in the independent paraphrase set. They missed different records. Magi found the pear preserve, OpenClaw found the violin repair, and both missed the hikers’ refuge. The two undated questions about the most recent observation returned the correct original first in Magi and second in OpenClaw.

| Frozen questions | Criterion | Magi | OpenClaw |
| --- | --- | ---: | ---: |
| Named subjects, including the two-source workshop question | All originals in first five | 7/7 | 7/7 |
| Original low-overlap paraphrases | Original in first five | 2/2 | 2/2 |
| Independent historical paraphrases | Original in first five | 6/8 | 6/8 |
| Independent undated “most recent” questions | Newer original first | 2/2 | 0/2 |
| Independent named subjects or exact wording | Original first | 4/4 | 4/4 |
| Two updated values with different wording, plain question | Newer locker / studio meter rank | 2 / 4 | 2 / outside five |
| Same two updated values, explicit “latest” wording | Newer locker / studio meter rank | 2 / 4 | 2 / outside five |

On the last two rows the expected originals are the same for both wordings. Neither system put either newer original first. Four questions also supply a structured seven-day filter. OpenClaw’s built-in manager accepts no date-range argument, so those cases are excluded from the comparison. The Magi journey reports their results separately. [Frozen fixtures and native results](../README.md#passive-source-recall)

## Measurement

The November 26, 2026 run used Magi `dc0c65f25`, OpenClaw `978bc53e80` and Node 22.22.3. A second run at Magi `d585f0856` returned the same peer ranks. Each original was ingested through the Magi source SDK into a temporary SQLite database. OpenClaw received one Markdown file per observation, with the stored L1 statement as its contents and the observation time as its filesystem modification time. Filenames are hashes of the source and object IDs to prevent query hints. The shared embedding adapter supplies the actual first-chunk vectors stored by Magi and verbatim question vectors from the same installed `bge-small-zh-v1.5` encoder.

OpenClaw’s built-in `MemoryIndexManager.sync` indexed 57, 92 and then 96 files into the same number of chunks at each stage. Its `search` used native sqlite-vec, SQLite FTS and default hybrid scoring with a five-result limit. Default vector and text weights are 0.7 and 0.3, minimum score is 0.35, and temporal decay is disabled. All observations are ingested in a single run using synthetic historical timestamps. The search runs without an answer model or network credentials. [OpenClaw manager at the tested revision](https://github.com/openclaw/openclaw/blob/978bc53e80cccdc23d42324b18c4d20cd4749315/extensions/memory-core/src/memory/manager.ts) · [OpenClaw defaults](https://github.com/openclaw/openclaw/blob/978bc53e80cccdc23d42324b18c4d20cd4749315/src/agents/memory-search.ts#L109-L117)

A question counts when all required originals appear in the first five, each with the expected answer text. OpenClaw identifies each original by its cited file path. Magi’s native journey also verifies the connection, source, object, version and event ID. This measures retrieval over prepared memories. The peer’s capture, extraction, retention, deletion, chat answer quality and operating costs are outside this test.

## Reproduce

Use the Magi backend test environment, the installed local BGE model, Node 22.14 or newer and a checkout of OpenClaw. With the pinned OpenClaw source and its dependencies already installed, run these commands from the Magi repository root.

```sh
export MAGI_EVAL_LOCAL_EMBEDDING_DIR="$HOME/.magi/cache/models/embed/bge-small-zh-v1.5"
python -m pytest -qs backend/tests/memory/journeys/test_passive_recall.py
MAGI_EVAL_PASSIVE_HOLDOUT=1 python -m pytest -qs backend/tests/memory/journeys/test_passive_recall.py
PYTHONPATH=.:backend/src:backend/tests python -m benchmark.passive_recall.openclaw \
  --openclaw-source /path/to/openclaw --model "$MAGI_EVAL_LOCAL_EMBEDDING_DIR"
```

For a source checkout without dependencies, this setup puts a copy, the npm cache and runtime dependencies in a disposable directory. Only dependency installation needs network access. The runner loads the memory manager and SDK from the Git source via its TypeScript path mappings. It reports per-question ranks in fixture order and verifies every file, chunk, vector index and FTS stage.

```sh
scratch=$(mktemp -d)
git clone --no-local /path/to/openclaw "$scratch/openclaw"
git -C "$scratch/openclaw" checkout --detach 978bc53e80cccdc23d42324b18c4d20cd4749315
npm install --prefix "$scratch" --cache "$scratch/npm-cache" --ignore-scripts --no-audit --no-fund \
  openclaw@2026.5.4 tsx@4.22.0 sqlite-vec@0.1.9
PYTHONPATH=.:backend/src:backend/tests python -m benchmark.passive_recall.openclaw \
  --openclaw-source "$scratch/openclaw" --model "$MAGI_EVAL_LOCAL_EMBEDDING_DIR"
```

## Independent Magi retrieval challenge

The [frozen challenge](../../backend/tests/memory/journeys/fixtures/recall_challenge.json)
contains 100 answerable questions (50 Chinese, 50 English) and 30 controls with
missing attributes, incorrect subjects, unobserved actions or no record. Of the
100 questions, 20 concern browser history and 15 each concern media playback,
photos, calendars and Git. A further 20 each need two original records from
different sources. The test imports these 120 synthetic historical records and
60 more recent distractors from 20 repeating templates. Photos and media are
text descriptions. The 50–1034 day historical ages are assigned at ingestion. No data
source, long-term retention period or chat generation is simulated beyond
these replay inputs.

Run from the repository root with a managed local model already installed.
Leave out both embedding variables to measure lexical retrieval. Optionally
supply `MAGI_EVAL_LOCAL_RERANKER_DIR` and `MAGI_EVAL_RERANKER_VARIANT` for an
installed cross-encoder. No chat model or remote service is used. Background
L2 extraction is disabled to avoid replaying queued jobs without a model.

```sh
MAGI_EVAL_LOCAL_EMBEDDING_DIR="$HOME/.magi/cache/models/embed/bge-small-zh-v1.5" \
MAGI_EVAL_EMBEDDING_VARIANT=fp16 \
MAGI_EVAL_RECALL_REPORT=/tmp/magi-challenge.json \
python -m pytest -qs backend/tests/memory/journeys/test_recall_challenge.py
```

The [runner](../../backend/tests/memory/journeys/test_recall_challenge.py) uses
the source ingestion and `memory_query(limit=5)` path. It validates all returned
originals against the event, body, connection, source, object and version.
Each report includes the fixture digest, model configuration, ingestion and
query durations, question IDs, source object IDs, per-stage ranks and counts.
Cold timing is the first tool call after ingestion. Warm percentiles cover the
remaining 129 calls, with test instrumentation included. Compare timings under
similar system load.

* `top5` requires **all** specified records in the actual tool response.
  `single_top1` uses only the 80 single-record questions.
* Stage ranks are one-based. Missing ranks are null. The stages track vector
  and BM25 branches, raw RRF, the selected hydration pool, heuristic ranking,
  L1 output after optional reranking, ResultFusion output, then projected
  findings before final paging. Parallel plans use the best observed rank per
  original per stage. Internal ranks are diagnostic and do not imply delivery.
* `controls_not_sufficient` measures whether the tool withheld the
  `sufficient` flag. Also compare `retrieved_and_sufficient` and
  `missed_but_sufficient` to detect overconfidence or blanket abstention.
  These signals do not measure correctness of a generated answer.
* `evidence.target_levels` counts the 120 required originals, including
  both originals in each two-source question. A missing original is
  `missing`. A visible one is `unassessed` if the tested code did not
  grade that record during the final page check. The observer records
  `direct`, `conditional`, `contextual` and `insufficient` only when
  issued by that check. Earlier reranking and projection calls do not count.
  `non_target_levels` covers all other visible records, including controls.
* `evidence.rejection_reasons` counts the coverage reason for each question
  without a sufficient result, using `unspecified` when no reason was given.
  For answerable questions marked sufficient, `sufficient_no_target_visible`
  means none of the requested originals was returned. The overlapping
  `sufficient_only_non_target_direct` counts questions where only distractors
  received a direct grade. `sufficient_all_targets_direct` requires every
  requested original to be direct. `controls_sufficient` counts false claims
  on the separate 30 controls. See `evidence_breakdown` for groups and languages.
* Set `MAGI_EVAL_REQUIRE_TARGETS=1` alongside the report path to enforce at
  least 95/100 at L1 rerank top 20, 90/100 at tool top five, 60/80 first hits
  and 29/30 controls withheld. The JSON is written before checking targets.
  Without a report path, CI only checks fixture integrity and scoring rules.

For a paired comparison, run the same tests, fixture and model assets in both
source revisions. Keep the question IDs and digest fixed. Use a separately
authored set for future blind evaluation after inspecting individual misses.

### Paired model results

December 12, 2026. The same source fixture and model files ran against
`7c71bb7fd` and `333b6b305`. The earlier checkout used the new measurement
harness. The set was authored separately from the eight regression queries.
Aggregate results informed later evidence checks, so use a new set for
prospective evaluation. Arrows show the paired runs. Language columns
describe the latter run only.

| Encoder and reranker | L1 top 20 /100 | Tool first /80 | Tool top five /100 | Chinese /50 | English /50 | Controls withheld /30 |
| --- | --- | --- | --- | --- | --- | --- |
| Lexical | 50 → 50 | 13 → 10 | 27 → 41 | 22 | 19 | 9 → 29 |
| BGE | 89 → 90 | 33 → 43 | 61 → 75 | 49 | 26 | 10 → 29 |
| BGE + GTE | 89 → 90 | 38 → 52 | 80 → 82 | 42 | 40 | 10 → 29 |
| Snowflake | 98 → 99 | 30 → 62 | 65 → 93 | 44 | 49 | 9 → 29 |
| Snowflake + GTE | 98 → 99 | 49 → 57 | 84 → 94 | 45 | 49 | 10 → 29 |

BGE is `bge-small-zh-v1.5` FP16. Snowflake is
`snowflake-arctic-embed-m-v2.0` quantized. GTE is
`gte-reranker-modernbert-base` quantized. Older reranking inputs included
numeric occurrence timestamps and repeated runs varied. Use the matched
background-worker settings above when comparing snapshots.

**Answerability remains a separate failure.** BGE retained 59 previous hits,
gained 16 and lost two. Cases with incomplete retrieval but a sufficient
verdict fell from 30 to zero. Cases with complete retrieval and a sufficient
verdict also fell from 41 to zero. This latter result was zero across all
five final configurations. A rule that always abstains can satisfy the
control threshold. Inspect positive coverage before treating the four
retrieval targets as a release criterion.

A separate local Llama 3 probe used BGE, rule intent and a test bridge to
the expansion and verification calls. It recovered all eight previously
seen paraphrases. Only two received a sufficient verdict. One of the 30
controls received a false sufficient verdict and two verification calls on
controls timed out. The probe did not run the 100 new positives with a
generative model or measure the final chat answer.

For a mixed-language collection, prefer the quantized Snowflake option
when resources permit. BGE did better on the Chinese subset. The encoder
files including external weights were about 296.5 MiB and 45.2 MiB,
respectively. In this run, pairing GTE with Snowflake gained one complete
retrieval but lost five first-place hits and increased latency. Keep the
reranker optional. Existing installations retain their model choice.
Changing encoders requires rebuilding the corresponding vectors.

### Real chat answers on the same 130 questions

Use a loopback OpenAI-compatible endpoint with native tool support. This run
creates fresh sessions over the same synthetic records and passes a typed
owner message through the production `ChatTaskAgent.execution_scope` and
admission with the Xiaoman persona. The offline development test uses a
separate synthetic corpus and mock transport. Keep the frozen 130 questions
and their answer key out of development prompts and tuning.
The harness exposes only `memory_query`. Production admission and the agent
loop decide whether to read memory. The harness never supplies answer keys,
forces calls or injects preselected records. This skips desktop transport,
full capability selection, tool competition, account sync and background L2
extraction. Retrieval intent classification and expansion are disabled.
Verification uses the same local provider as chat. Its optional effort
setting is applied only to JSON
requests without tools. The ordinary chat requests keep their provider defaults.

```sh
export MAGI_EVAL_BASE_URL=http://127.0.0.1:11434/v1
export MAGI_EVAL_MODEL=qwen3.5:9b
export MAGI_EVAL_LOCAL_EMBEDDING_DIR=/path/to/snowflake-arctic-embed-m-v2.0
export MAGI_EVAL_EMBEDDING_VARIANT=quantized
export MAGI_EVAL_VERIFIER_EFFORT=none
export MAGI_EVAL_CHAT_REPORT=/tmp/recall-chat.jsonl
python -m pytest -qs backend/tests/memory/journeys/test_recall_chat.py
python backend/tests/memory/journeys/recall_chat_scoring.py < "$MAGI_EVAL_CHAT_REPORT" > /tmp/grades.jsonl
```

Use a new report for each revision. To resume an interrupted run, keep the same
configuration and file. Every attempt remains visible. Report initial failures
and retries separately. Set `MAGI_EVAL_CHAT_IDS` to comma-separated IDs for a
smoke test. A zero-based shard such as `MAGI_EVAL_CHAT_SHARD=0/2` requires its
own report and a server with sufficient concurrency.

The JSONL separates admission flags (`allow_memory_lookup`, `explicit`,
`verify_personal_fact`) from calls that reached the registered tool
(`registered_tool_invocations`). It includes original IDs at the tool boundary,
delivered text at the model boundary, provider request metadata and the final
answer. Use only reports from the same scoped admission version. Earlier runs
could complete with a denied lookup. The scorer and resumption share one
failure rule including local retrieval timeouts. A successful empty search
remains distinct from a refused or failed search. A completed
turn can still be wrong. Compare each answer to the independent rubric and
actual delivered evidence. The offline scorer accepts known whole answers only.
Review free-form replies, conditions, added claims and source attribution by
hand. Count unanswered positives and safe negative refusals separately.

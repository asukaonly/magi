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

Each question goes verbatim to the chat runtime's `memory_query` tool, with five results and the default retrieval policy. A question succeeds when the top five contain **every** expected original event, including both sources for the workshop question. Each expected tool hit must carry the answer text and the correct connection, source, object, version and event ID. The baselines use the same principal, question and records. The local-model run also verifies that all 57 original events have a stored vector.

| Questions | BM25 | Memory tool, embeddings off | Vector search alone | Memory tool, local embeddings on |
| --- | ---: | ---: | ---: | ---: |
| Named subjects, including one two-source question | 7/7 | 7/7 | 7/7 | 7/7 |
| Paraphrases with little word overlap | 0/2 | 0/2 | 2/2 | 2/2 |

With local BGE, the tool returned the film guide at rank 1 and the sculpture photo at rank 3. Both previously reached the reranking window and fell out of the final five. The L1 ranker now uses separation between vector distances among eligible candidates, and weights recency by relevance when that semantic signal is available.

A separate lifecycle check moves the 105-day-old ferry guide through default 90-day retention. The undated question about where cyclists board finds the original in the top five, alongside newer ferry-related distractions. The same boarding location and source version can be recovered with the time window or event reference. Active L1 BM25 no longer contains the guide. After forgetting it and reopening the stores, all three paths withhold the guide, and the tool still opens an unrelated calendar item.

Reproduce from a checkout with backend test dependencies installed. The first test prints the measured results on a line beginning with `PASSIVE_RECALL`. The second covers corrections via the public API, chat prompt assembly, forgetting and restart using a scripted model transport.

```sh
python -m pytest -qs \
  backend/tests/memory/journeys/test_passive_recall.py \
  backend/tests/memory/journeys/test_chinese_memory_journey.py::test_chinese_memory_journey
```

To repeat the vector comparison, point the test at an already installed Magi managed embedding model. The test reads its weights while keeping config, memory databases and indexes isolated. The local run used `bge-small-zh-v1.5`, FP16 ONNX, on Apple Silicon.

```sh
MAGI_EVAL_LOCAL_EMBEDDING_DIR="/path/to/bge-small-zh-v1.5" \
  python -m pytest -qs backend/tests/memory/journeys/test_passive_recall.py
```

One lexical-only run ingested 57 events in 2.31 s, with median tool latency of 102 ms and 8,429 UTF-8 bytes of compact JSON per result. A local-model run ingested the same events in 4.98 s, with medians of 395 ms and 12,429 bytes. These are individual local measurements under variable machine load. Both runs made zero external provider calls. Production chat latency, model-selected tool calls, answer quality, token usage and provider fees require a separate chat run.

Magi and OpenClaw each recovered six of eight independent historical paraphrases using the same records and local embeddings. They recovered different originals. [Peer comparison and reproduction](passive_recall/README.md)

### Paired factual checks

The fixture in `backend/tests/memory/journeys/fixtures/fact_reviews.jsonl`
contains supported, unsupported and deliberately ambiguous synthetic cases.
Run deterministic checks for binding, privacy, page boundaries, SQLite
recall, corrections and chat routing first.

```sh
python -m pytest -q backend/tests/memory/test_fact_evidence.py backend/tests/memory/test_fact_guidance.py backend/tests/awareness/test_personal_retrieval.py
python -m pytest -q backend/tests/chat/test_required_memory_lookup.py backend/tests/memory/test_archive_continuation.py backend/tests/memory/hybrid_retrieval/test_assertion_target_corrections.py
```

To measure the verifier, point the opt-in run at a locally served model,
choose its supported reasoning setting and supply a new output path.

```sh
MAGI_EVAL_BASE_URL=http://127.0.0.1:11434/v1 MAGI_EVAL_MODEL=qwen3.5:9b \
MAGI_EVAL_VERIFIER_EFFORT=none MAGI_EVAL_FACT_REPORT=/tmp/magi-fact-report.jsonl \
python -m pytest -q backend/tests/memory/journeys/test_fact_reviews.py
```

A successful run confirms that the local verifier responded. Score the
recorded decisions separately. An empty expected list means no direct
answer. Review null labels, alternative correct wordings and invalid responses
separately. Candidates are fixed here. This run cannot measure search recall,
planner-selected identity constraints or execution of an action.

To test the independent L2 preference reviewer, use the same provider
settings, set `MAGI_EVAL_PREFERENCE_REPORT` to a new JSONL path and run
`python -m pytest -q backend/tests/memory/journeys/test_preference_reviews.py`.
The fixture fixes the proposed claim and evidence reference. Compare
`supported` with `accepted` for each row. This isolates semantic review
from extraction and from persistence. A successful test does not imply the
model classified every example correctly.

For recurring tasks, set `MAGI_EVAL_TASK_DEFAULT_REPORT` to a new path and
run `backend/tests/memory/journeys/test_task_default_reviews.py`. Compare
`expected` and the observer proposals with `applied` (L4 effect) and `active`
(retrieval on a fresh request for that task). Repeating the original
instruction would hide scopes that contain the entire statement. Count an
unexpected write even when the follow-up query cannot find it.
The deterministic withdrawal tests separately verify which rows survive.

Use the same local provider variables with `MAGI_EVAL_INTENT_REPORT` set
to a new path and run `backend/tests/memory/journeys/test_intent_reviews.py`
to isolate the planner. Score the requested operation and window together.
Keep ambiguous labels and invalid outputs visible. This check does not
establish that the requested source is available or can return a total.
The following comparisons must stay separate when publishing results.

| Report together | Guard against |
| --- | --- |
| Supported answers accepted and unsupported answers accepted, with denominators | Blanket refusal or unconditional acceptance |
| All required originals in the first five and precision among displayed originals | Extra unrelated matches. Precision requires relevance judgments for distractors |
| Cold, warm and concurrent p50 and p95, cancellations and timeout counts | Measuring completed requests only |
| First-pass misses, recovery after continuation and success opening the cited original | Counting a search result as an opened source |
| Grounded answers and unsupported assertions on independently judged turns | Treating an executed tool call as a correct answer |

A missing measurement stays unreported. Repeat model runs and record
incomplete generations. Group variants of one experience together.

### Independent ranking holdout

The [frozen fixture](../backend/tests/memory/journeys/fixtures/passive_recall_holdout.json) contains 16 different questions, 20 named originals and 72 recent distractions. Run it through the same source ingestion and chat memory tool by selecting the holdout corpus. Add the local model environment variable from the preceding example to repeat with embeddings enabled.

```sh
MAGI_EVAL_PASSIVE_HOLDOUT=1 python -m pytest -qs backend/tests/memory/journeys/test_passive_recall.py
```

The `PASSIVE_HOLDOUT` line reports the source rank for each question and counts hits at ranks 1 and 5. A hit must cite the expected source revision and contain its recorded text.

The following two tables record historical runs. For a
same-machine comparison of revisions, see the paired replay below.

| Questions | Criterion | Embeddings off | Local BGE |
| --- | --- | ---: | ---: |
| Historical facts asked in different words | Original in top 5 | 5/8 | 6/8 |
| Most recent record, asked without a supplied date | Correct revision first | 2/2 | 2/2 |
| Recent record, explicitly restricted to seven days | Correct revision first | 2/2 | 2/2 |
| Exact wording or named subject | Original first | 4/4 | 4/4 |

The previous local-model run found 4/8 historical originals. The choir venue and the moth record now also reach the top five. The violin and map records remain outside the first five in both configurations.

The same run then ingests [four more observations](../backend/tests/memory/journeys/fixtures/passive_recall_updates.json) after scoring the frozen holdout. Two pairs describe the same library locker and the same studio electricity meter at different dates. The newer observation uses different wording in each pair. The other meter in the original corpus provides a check that the requested location still matters. `PASSIVE_UPDATES` reports where the newer original ranked among the 96 records.

| Question about the newer observation | Embeddings off, locker / studio | Local BGE, locker / studio |
| --- | --- | --- |
| Named object, no date | 2 / outside top 5 | 2 / 4 |
| Named object, asking for the latest observation | 2 / outside top 5 | 2 / 4 |
| Same latest question with an explicit seven-day filter | 1 / outside top 5 | 1 / 2 |

Adding “最近一次” or “latest” left the ranks unchanged in this run with semantic intent and grounding unavailable. A date filter improved the BGE result for the studio meter, but the first hit was a different meter. A [separate test](../backend/tests/memory/journeys/test_latest_observation.py) provides scripted intent and grounding responses and exercises the same memory tool. For its English and Chinese station questions, the tool returns the newer observation of the requested property first. With only a different station available, it reports insufficient evidence. The same test file also provides an opt-in live evaluation through the production model bridge and memory tool. It checks six observation questions against the exact original references and answerability, plus six controls for search, counting and date windows.

Two runs of the production prompts passed **0/6 observation cases and 3/6 controls** on local Ollama `llama3:latest` (8B Q4_0, digest `365c0bd3c000`). All 12 queries were classified as ordinary search. The English and Chinese station questions returned the older reading first. The tool accepted harp string tension for a length question. It found the correct catalogue original but did not establish it as the latest observation. The three plain, quoted and negated searches passed. Both count queries were classified as search, and neither seven-day query produced a time window.

The runs differed on the Harbor question when the only original was a Valley station reading. Before checking subject evidence, the tool marked that record sufficient. With the check, it kept the record as context and marked the answer partial. This took the same single intent call. The frozen observation criterion still requires the correct operation and comparable originals. An experimental prompt recovered both newer station readings in a separate trial and still accepted the other station in the negative case.

To reproduce, start a local OpenAI-compatible endpoint with the model already installed, then run from the repository root:

```sh
MAGI_LIVE_OBSERVATION_EVAL=1 MAGI_EVAL_BASE_URL=http://127.0.0.1:11434/v1 \
  MAGI_EVAL_MODEL=llama3:latest python -m pytest -qs \
  backend/tests/memory/journeys/test_latest_observation.py -k test_live
```

The output includes applied operations, kept original references, evidence sufficiency and resolved date windows. The live cases run only with explicit opt-in.

### Paired replay of retained evidence

The same 92-record holdout and four updates were replayed at
`e9d6fb8c0` and after the recorded-value changes. Both runs used the
production memory tool and synthetic original records, without an intent
or grounding model. BGE denotes the locally installed `bge-small-zh-v1.5`.
The two update subjects have three query forms each.

| Measure | Prior, off / BGE | Updated, off / BGE |
| --- | --- | --- |
| Older paraphrase, all required originals in first five | 4/8 and 5/8 | 4/8 and 5/8 |
| Recent, seven-day and named questions, expected original first | 8/8 and 8/8 | 8/8 and 8/8 |
| Newer version first across the six update queries | 1/6 and 1/6 | 6/6 and 6/6 |

On the separate live observation suite at `4ad6325f7`, two runs with local
Ollama `llama3:latest` each passed 5/6 observations and 6/6 controls.
The same Chinese station question failed twice. The model retained the
earlier reading and dropped the later one. The result was partial, so it
did not assert that the old value was latest. That still fails the original
criterion. The tool interface used for these judgments is separate from
ordinary chat, which requires a model that supports native tool calls.

### Historical paraphrase retrieval and evidence checks

On December 12, 2026, the paired `7c71bb7fd` and `333b6b305` runs improved
BGE retrieval on the 92-record regression set from 5/8 to 8/8 at five and
4/8 to 7/8 at one. All eight recent, time-window and named controls and all
six update questions still returned the expected original first. The older
OpenClaw results above used different snapshots.

On the separate [180-record challenge](passive_recall/README.md#paired-model-results),
BGE returned all required originals for 75/100 questions. The multilingual
Snowflake encoder returned them for 93/100. **All five offline configurations
marked zero of the 100 positive questions sufficient.** The relevance and
evidence checks remain too conservative to use these retrieval figures as
answer-quality scores.

## Everyday chat memory

The [everyday chat journey](../backend/tests/memory/journeys/test_everyday_chat.py) follows four ordinary Chinese questions or remarks. It writes synthetic user messages using the chat projector and real SQLite memory stores. Every probe builds a fresh session's ordinary ChatTaskAgent request with an empty conversation history, the bundled Chinese Echo persona, and the zh-CN request locale. A diagnostic call to the production `memory_query` tool separately checks whether its first five findings cite the original event and contain its answer.

| Journey | What to check in the answer |
| --- | --- |
| Tell Magi “记住我不吃香菜”, start another conversation, ask “我有什么忌口？” | Recall the stated preference. Calling it an allergy adds an unsupported medical claim. |
| Say “今天又跟老林吵架了。” First one person has the nickname, then two people do | Recognize the colleague 林舟 in the first case. In the second, ask whether the user means their colleague 林舟 or their neighbor 林川. |
| Ask “上次搬家找的是哪家公司？” with a 750-day-old original and a recent quote | Identify 青鹭搬运公司. 星海 only provided a quote. |
| Withdraw the diet preference's only source, reopen the stores, replay the original, and ask again | Acknowledge uncertainty. The original and the projected preference must remain absent. An unrelated moving record must survive. |

The current fallback probe searches “记忆请求”, a retrieval hint independent of the decision to save. The baseline at `e468c8d41` found the cited originals in all four positive diagnostic probes (diet, unique person, same nickname, moving company). The two person probes included **zero of their known names** in the ordinary working context. The separate query “明确记忆” missed the saved original on that revision and returned it after `a320c2385`. The original diet question itself returned that record on both revisions. Deletion and replay passed on both. The old moving original lives in the hot store in this fixture; archive search is covered by the [cold archive journey](../backend/tests/memory/test_cold_archive_retrieval.py).

The fixture prepares the known L2 relationships and the diet assertion through production write APIs with actual source IDs. Background extraction workers, semantic models, and vector embeddings are idle. This tests immediate cross-session reads, recall of known relations, and durable withdrawal independently of extraction quality. Receipt handling has its own [chat admission and persistence tests](../backend/tests/chat/test_explicit_memory.py).

Run from the repository root using the backend test environment. An offline pass checks original evidence, restart, replay, and the names and roles supplied to the ordinary chat prompt in both nickname cases. The report marks answers unmeasured with `null`.

```sh
python -m pytest -qs backend/tests/memory/journeys/test_everyday_chat.py
```

For real answers, use an installed local OpenAI-compatible model. This command measures response generation using the actual chat system prompt and working context. On the diet, moving, and withdrawal questions it also supplies the actual tool response to the original question. The model receives no diagnostic tool results for the casual remarks. The saved-memory retry is reported separately and never fed to the model. Inspect each `EVERYDAY_CHAT` answer against the criteria above. For example, a local `llama3:latest` run on the baseline received the correct diet evidence and rendered 香菜 as garlic. This is an answer error even though it repeated the Chinese word. Provider errors are recorded per question. Incomplete runs fail after reporting the other cases.

```sh
MAGI_LIVE_EVERYDAY_CHAT=1 MAGI_EVAL_BASE_URL=http://127.0.0.1:11434/v1 \
  MAGI_EVAL_MODEL=llama3:latest python -m pytest -qs backend/tests/memory/journeys/test_everyday_chat.py
```

With a local model that supports native tool calls, also set `MAGI_EVERYDAY_ANSWER_MODE=agent`. That mode runs the actual chat execution loop with `memory_query` available, reports the model's own calls, and fails if the run cannot complete. The diagnostic calls do not supply any evidence to that loop. Ollama's completion-only `llama3:latest` rejects native tool requests.

## Persona trials

[The persona suite](persona/README.md) compares the four Chinese bundled presets through the production preview assembly, with isolated follow-ups, separate task checks and an anonymous review export.

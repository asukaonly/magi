# LongMemEval-S, 12 L1 answers and one paired memory question

On December 1, 2026, Magi answered a fixed 12-question English sample through its memory evaluation API with L1 retrieval and local embeddings. The first question also ran on L1+L2+L3. The run used the local benchmark code through commit `5b8f43a1a`. [Per-answer measurements and model outputs](measurements.json)

## The paired question

`07741c45` asks “Where do I currently keep my old sneakers?” The older conversation says “under my bed”. The newer conversation places the shoes on a shoe rack in the user's closet. Both pieces of evidence reached the top five in both arms.

| Measured at query time | L1 | L1+L2+L3 |
| --- | --- | --- |
| Answer | Recommendations about rental cars and cargo pants | Advice to use a shaded area or UV-resistant storage bag |
| Blind grade | Incorrect | Incorrect |
| Rank of older / current source turn | 1 / 5 | 1 / 4 |
| Retrieved original turns after expansion | 6 | 6 |
| L3 summaries passed to answering | 0 | 0 |
| Query time, one request per arm | 24.53 s | 15.13 s |
| Model calls for intent and answering | 2 | 2 |
| Reported input / output tokens for both calls | 6,987 / 1,020 | 6,987 / 277 |
| Answer prompt submitted / retained by Ollama | 11,109 / 4,108 tokens | 9,390 / 4,108 tokens |

The candidate classified the question as `current_state`, queried L2, got zero results, and fell back to L1. Its four stored L3 summaries were outside the selected plan. The local model truncated both answer prompts. The persisted traces establish which original records retrieval returned, but do not preserve the exact tokens the model saw after truncation. The candidate also generated fewer tokens. Each timing is a single observation.

## Cost of preparing the paired history

Full-arm preparation took **45 min 18 s** from the start of ingest to finalized embeddings, including the gateway interruption, meter switch and recovery. Of 261 L2 projection jobs, 248 completed, eight failed the JSON contract and five timed out after five attempts. The store contained seven grounded claims, three trait assertions, 49 episodes and zero graph edges.

All four historical L3 windows produced embedded rule-based fallback summaries. The hour, day, week and month summaries had 12, 12, 72 and 120 independently verified source turns respectively. A turn may occur in multiple windows. The original four-window request exceeded the 300-second IPC deadline after storing the hour window. The same isolated database and historical cutoff were reused for the remaining windows before formal QA.

The preparation meter recorded 122 local model requests. The 105 HTTP 200 responses reported 660,907 input and 34,064 output tokens. Seventeen disconnected requests had no token counts. Before the meter switch, the upstream model could continue computing after a client timeout. Elapsed time therefore includes retry, abandoned-work and recovery costs on this machine.

## L1 results on all 12 questions

The independent reviewer marked **0 of 12 answers correct**. The first five distinct original turns reached an annotated answer session on 9/12 questions, included any annotated turn on 8/12, and included every annotated turn on 6/12.

| Question type | Correct answers | Any annotated turn @5 | All annotated turns @5 |
| --- | ---: | ---: | ---: |
| knowledge-update | 0/2 | 2/2 | 2/2 |
| multi-session | 0/2 | 2/2 | 0/2 |
| single-session-assistant | 0/2 | 0/2 | 0/2 |
| single-session-preference | 0/2 | 0/2 | 0/2 |
| single-session-user | 0/2 | 2/2 | 2/2 |
| temporal-reasoning | 0/2 | 2/2 | 2/2 |

Median query time was 15.07 s and nearest-rank P95 was 24.53 s. The local usage ledger recorded 24 of 24 calls with usage, totaling 83,958 input and 5,947 output tokens. Ollama truncated the answering prompt on 12/12 questions. The answering call requested a maximum of 4,096 output tokens on a model with an 8,192-token context. These results describe the memory evaluation API with this input budget.

## Protocol

The source is the English `longmemeval_s_cleaned.json` release of [LongMemEval](https://github.com/xiaowu0162/LongMemEval#-dataset-format), SHA-256 `0a2383ab4ba1e6578fddc00e37c51bd5f46310389c4b1f6511a10cfe1ba73c28`. The [frozen selection](../blind-l1-s/README.md#protocol) takes two answerable questions per question type, ordered by the SHA-256 of each eligible question ID. Each question receives its full supplied history, including distractors. The frozen JSON used for replay has SHA-256 `ae3f1af042b9ddffc9b32191c07680443df10adc6ab22861f91ac854c49d9a4f`.

Each question and arm used an isolated Magi service and SQLite data directory. The Rust gateway and Python worker ingested the supplied user and assistant turns as chat records. Gold answers and the dataset's answer-bearing flags were available only for scoring. Across 12 questions, the baseline stored 5,949 turns in 585 sessions. Local BGE-small-zh-v1.5 (FP16, 512 dimensions) indexed 5,944 nonblank turns as 19,836 vectors. On the paired question both databases contained the same 527 original turns, timestamps, roles and 49 session IDs, with 1,610 vectors each.

Both arms used auto retrieval with a request for five hits, the same answering system prompt and the same locally served `llama3:latest` (8B Q4_0, digest prefix `365c0bd3c000`). The candidate enabled L2 extraction and generated L3 summaries at the replayed historical cutoff. Both arms had L4 disabled. Answer accuracy comes from a separate Codex reviewer who saw anonymized answers, questions and references and applied the dataset's task-specific rubric. The pilot used one paired question and excluded abstention. The dataset authors' full-run evaluator and this local review are separate grading procedures.

Session and annotated-turn hits use the first five distinct **original dialogue turns**, even when retrieval expands the evidence it passes to the answering model. Count “all” only when every annotated turn for a question appears in that top five. Query latency includes retrieval and answer generation. The nearest-rank P95 of 12 observations is their maximum. Report query tokens from the isolated usage ledger and preprocessing calls from the separately metered loopback provider. An interrupted request without a final usage record has unknown token consumption.

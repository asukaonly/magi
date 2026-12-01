# Frozen LongMemEval-S cloud comparison

The blind judge marked **9/12** L1 answers and **10/12** L1+L2+L3 answers correct. One paired grade improved, and all other grades matched. The changed grade was for `1d4da289`. The baseline used rule fallback after its intent request failed and returned 13 L1 records. The full arm used model classification and returned nine L1 records. Neither returned derived evidence on that question. The three questions that did return L2 records were correct in both arms. This frozen diagnostic sample contains two answerable questions in each of six categories.

| Measured on the same 12 questions | L1 | L1+L2+L3 |
| --- | --- | --- |
| Correct answers | 9 | 10 |
| Annotated session in the first five distinct original turns | 9 | 10 |
| Any annotated turn in the first five | 8 | 8 |
| All annotated turns in the first five | 6 | 6 |
| Median wall-clock query duration (s) | 21.33 | 20.64 |
| Nearest-rank P95 query duration (s) | 49.39 | 38.05 |

| Question type | L1 correct / 2 | L1+L2+L3 correct / 2 |
| --- | --- | --- |
| knowledge-update | 2 | 2 |
| multi-session | 1 | 1 |
| single-session-assistant | 1 | 2 |
| single-session-preference | 1 | 1 |
| single-session-user | 2 | 2 |
| temporal-reasoning | 2 | 2 |

## Stored and retrieved evidence

Each arm indexed 5,949 public turns from 585 sessions into 19,836 physical vector rows. The full arm returned L2 records on **3/12** queries. Its answering prompts contained L3 reflections on **0/12** queries. Of 48 requested historical windows, 48 produced a summary with verified same-question evidence links. The stored generator labels were `rule-summary` (21), `temporal-llm` (27).

Both arms used BGE-small-zh-v1.5 FP16 and indexed matching source text and chunk positions. Of 19,836 physical vectors per arm, 19,442 matched byte-for-byte. The largest absolute component difference was 0.00008484 and the lowest cosine similarity was 0.99999999551. The corpus audit records the text hashes, byte equality, maximum absolute vector difference and minimum cosine similarity per question. [Source and vector audit](corpus-audit.json)

The arms returned 81 and 65 original turn IDs respectively after evidence expansion. Ranking metrics use the first five distinct original turns. The query traces recorded 12 cloud-policy exclusions in L1 and eight in the full arm. None of the 146 returned original turn IDs matched the 84 frozen source IDs that the offline cloud-policy check would exclude.

## Metered cloud usage

| Arm and stage | Calls | Input | Cached reads¹ | Cache writes¹ | Output | Failed / missing usage | Known catalog subtotal (USD) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| L1 ingest | 0 | 0 | 0 | 0 | 0 | 0 / 0 | $0.00000 |
| L1 query | 31 | 155,328 | 46,143 | 107,141 | 3,778 | 2 / 2 | $0.01595 |
| L1+L2+L3 ingest | 1344 | 14,999,085 | 171,567 | 14,819,761 | 733,211 | 0 / 0 | $2.22157 |
| L1+L2+L3 query | 33 | 161,520 | 79,194 | 80,530 | 4,141 | 0 / 0 | $0.01311 |

The formal arms recorded 2 failed auxiliary or provider requests and 2 calls without usage. Known priced calls total $2.25062. Two L1 intent requests received HTTP 400. Both questions reached the answer model successfully through the product fallback. Missing rows do not count as zero-cost requests.

¹ Cached reads and writes are subsets of input tokens. Provider-reported request usage feeds the repository’s per-request price tiers. USD amounts are catalog estimates. Preflight and discarded relay queries have separate stage totals. Local embedding compute and blind judging are outside the two measured arms. [Measurements](measurements.json) · [Compressed request ledger](usage.jsonl.gz)

The blinded judge used 24 calls, 4,301 input tokens and 43 output tokens.

## Protocol and boundaries

Product revision `5fecc25d7b82afa917aae5070609cf8be59f5b58`. Each arm used the same `gpt-6-luna` model, top-five automatic query, question clock, answering system prompt and temperature setting. The configured input/output policy used a 1,050,000-token model window and allowed 4,096 output tokens per answer. Every final trace confirmed a cloud recipient and an estimated prompt within its model input capacity. The raw frozen sample has SHA-256 `ae3f1af042b9ddffc9b32191c07680443df10adc6ab22861f91ac854c49d9a4f`.

Independent service and database snapshots isolate each question and arm. Only the public conversation history entered ingestion. Gold answers and annotated turn labels were reserved for scoring. The full arm enabled L2 extraction and hour, day, week and month L3 summaries at the replayed historical cutoff. L4 was disabled in both arms.

An initial loopback metering pass made retrieval apply local-recipient privacy rules. Both arms were queried again in full through an authenticated forward proxy with a cloud-classified logical destination. Only these final answers were graded. Completed public preparation snapshots were reused after source verification and matching provider-bound payload fingerprints for six L2/L3 request types under the two routes. [Ingestion transport fingerprints](ingest-transport.json)

The background L2/L3 preparation paths do not apply the answering path’s recipient-specific source filter. Separate offline inspection found that synthetic source content excluded by the cloud retrieval policy can reach extraction and summary prompts. No personal Magi history was used. This run evaluates retrieval under cloud privacy rules and does not establish equivalent protection during background preparation.

The review shuffled all 24 answers and removed arm identities. The pristine LongMemEval judge from revision `982fbd7045c9977e9119b5424cab0d7790d19413` applied the upstream task-specific prompt to one answer at a time using `gpt-4o-2024-08-06`. Per-case labels and retrieval outcomes are in the measurements. The small sample, differing upstream intent outcomes and single judging pass limit attribution of the observed one-answer difference.

## Reproduce

Create the frozen sample with the published selection and then run the two ingestion/query commands in the backend runbook against a configured cloud provider. Set `LONGMEMEVAL_ROOT` to the upstream judge checkout at the revision above. [Frozen sample](../blind-l1-s/README.md#reproduce) · [Cloud protocol and blind grading](../../RUNBOOK.md)

To rescore the archived answers, run from the Magi repository root after setting `LONGMEM_DATA` to the frozen sample and `LONGMEM_OUT` to a fresh output directory.

```bash
RESULT=benchmark/longmemeval/results/paired-s12-cloud
python -m benchmark.longmemeval.compare_answers prepare \
  --dataset "$LONGMEM_DATA" --baseline "$RESULT/l1.jsonl" --candidate "$RESULT/full.jsonl" --out "$LONGMEM_OUT/blind"
python -m benchmark.longmemeval.grade_blind --review "$LONGMEM_OUT/blind/review.jsonl" \
  --dataset "$LONGMEM_DATA" --evaluator "$LONGMEMEVAL_ROOT" --judge gpt-4o --output "$LONGMEM_OUT/blind/graded.jsonl"
python -m benchmark.longmemeval.compare_answers score --review "$LONGMEM_OUT/blind/graded.jsonl" --key "$LONGMEM_OUT/blind/key.json"
```

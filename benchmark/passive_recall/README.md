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

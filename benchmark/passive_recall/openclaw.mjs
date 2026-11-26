// Run with the peer's TypeScript loader. Only embedding inference is shared.
import assert from "node:assert/strict";
import { mkdir, readFile, utimes, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [source, input, output] = process.argv.slice(2);
const peer = (file) => import(pathToFileURL(path.join(source, file)).href);
const { MemoryIndexManager } = await peer("extensions/memory-core/src/memory/manager.ts");
const { registerMemoryEmbeddingProvider } = await peer("src/plugins/memory-embedding-providers.ts");
const stages = JSON.parse(await readFile(input, "utf8"));
const results = [];
const providerId = "offline-shared-bge";
const documentVectors = new Map();
const queryVectors = new Map();
const lookup = (table, text) => {
  const vector = table.get(text.trim());
  assert.ok(vector, "The peer requested text outside the indexed observations or frozen questions");
  return vector;
};
registerMemoryEmbeddingProvider({
  id: providerId,
  transport: "local",
  create: async () => ({
    provider: {
      id: providerId,
      model: providerId,
      embedQuery: async (text) => lookup(queryVectors, text),
      embedBatch: async (texts) => texts.map((text) => lookup(documentVectors, text)),
    },
  }),
});

for (const corpus of new Set(stages.map((stage) => stage.corpus))) {
  const workspace = path.join(process.env.OPENCLAW_STATE_DIR, corpus);
  await mkdir(path.join(workspace, "memory"), { recursive: true });
  const memorySearch = {
    provider: providerId,
    fallback: "none",
    model: providerId,
    store: { path: path.join(workspace, "index.sqlite") },
    sync: { watch: false, onSessionStart: false, onSearch: false },
  };
  const cfg = { agents: { defaults: { workspace, memorySearch } } };
  const manager = await MemoryIndexManager.get({ cfg, agentId: "main", purpose: "cli" });
  try {
    let count = 0;
    for (const stage of stages.filter((stage) => stage.corpus === corpus)) {
      for (const doc of stage.documents) {
        const filename = path.join(workspace, doc.path);
        await writeFile(filename, doc.text);
        await utimes(filename, doc.timestamp, doc.timestamp);
        documentVectors.set(doc.text.trim(), doc.vector);
      }
      count += stage.documents.length;
      for (const [question, vector] of Object.entries(stage.queries)) {
        queryVectors.set(question, vector);
      }
      await manager.sync({ reason: "benchmark", force: true });
      const status = manager.status();
      assert.equal(status.files, count);
      assert.equal(status.chunks, count);
      assert.equal(status.fts.available, true);
      assert.equal(status.custom.searchMode, "hybrid");
      assert.equal(status.vector.dims, stage.documents[0].vector.length);
      assert.ok(await manager.probeVectorAvailability(), "Native sqlite-vec index required");
      const hits = {};
      for (const question of Object.keys(stage.queries)) {
        hits[question] = await manager.search(question, { maxResults: 5 });
      }
      results.push({ name: stage.name, files: status.files, chunks: status.chunks, hits });
    }
  } finally {
    await manager.close();
  }
}
await writeFile(output, JSON.stringify(results));

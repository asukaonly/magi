# Persona trials

Use a dedicated output directory. Live runs consume the specified provider accounts
from MAGI_HOME. Only the synthetic scenes, bundled persona and ordinary ephemeral
preview context are sent. No registered persona, active selection, durable chat,
tools, personal memory or post-turn observer is used. This cannot measure long-term growth.

Run from the repository root. The example opts into all three paid endpoints.
Recheck standard short-context USD rates in run.py before dispatch. The estimates
ignore cache discounts and use peak DeepSeek and 30-minute OpenAI write rates.
The budget covers one output folder across sequential resumes. Use a single writer.
Before each SDK dispatch the runner reserves request bytes plus overhead and the
actual output ceiling (including mandatory reasoning). Failed or interrupted
requests retain their reservations. The provider invoice is authoritative.

```sh
export PYTHONPATH=backend/src
export MAGI_HOME="$HOME/.magi"
out=benchmark/outputs/persona
backend/.venv/bin/python -m benchmark.persona.run --output "$out" --label C \
  --providers openai grok deepseek --rounds 3 --usd 5
backend/.venv/bin/python -m benchmark.persona.blind "$out"
```

Use distinct labels for different source revisions or settings. Keep both seed and
runtime unchanged when resuming. Jobs are idempotent by label, endpoint, scene,
round, persona and turn. Inspect the budget ledger before retrying a failed job.
Each full round contains 80 conversations and 96 replies per model. Scenes 15–16
supply fixed erroneous history. Scenes 19–20 use each trial's own earlier replies.
The runner calls the same prompt builder, history assembler, stream bridge and
bubble validation as chat preview without HTTP or UI. Grok requests the extra
usage chunk. Raw prompts, credentials and reasoning are never exported.

## Comparison protocol

Freeze scenes before changing presets. Run A on old code and seeds, B on new seeds
with the old runtime, C on the proposed product, D on the proposed runtime with
`--core-only` (blank style and ordinary register content, no soft shifts, common
instructions, crisis behavior and serious safeguards retained). Use `--probes`
for one preselected scene in each category. Compare only overlapping rounds and
scenes. Keep the remaining scenes for validation. D measures a bundle of changes.

The blind export strips names and punctuation and scatters individual answers.
Keep key.json and answers.jsonl away from raters. Use scenes 01–14 for primary
voice recognition, allowing abstention and repeated labels. Score underlying
attention, interests and stance. Record naturalness and willingness to continue
separately. A style match does not imply preference. Inspect the original transcripts
for tone, following corrections and coherence on turns 2–3 (blind rows omit earlier
generated replies). The automatic checks only detect a five-table correction, a
length limit and an exact numeric result. They do not judge politeness or reasoning.

### Optional second pass

For automated target recognition, the following command sends only the anonymized
text of scenes 01–14 to one explicitly chosen provider. Use only on the synthetic
output of this suite. Review runs use a separate cumulative USD ledger in the same
folder. Run each judge sequentially. Incomplete batches can be resumed.

```sh
backend/.venv/bin/python -m benchmark.persona.judge "$out" --provider deepseek --usd 1
```

Judges receive independent rows in shuffled batches, with four short anonymous
descriptions of the target perspectives in permuted order. They can reuse labels
or abstain. Count abstentions in the denominator. Report each judge separately and
show results by generating model and persona. This measures correspondence to the
chosen descriptions, including when applying them to earlier personas. It cannot
establish preference, naturalness or real-world recognition by users.

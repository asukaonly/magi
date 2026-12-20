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

## Compare one changed persona

Freeze the holdout in `panel.json` before editing the persona. Run the baseline
on the original revision, then run only the changed persona on the new revision.
Use the same directory, model, sampling settings and number of rounds. The
comparison reuses the other three baseline speakers verbatim. Do not mix
revisions of the common prompt or the other speakers. A full baseline costs
68 replies per model per round. To save calls, only the target needs H09–H11.
The ordinary 20-scene suite is unchanged. The export itself is offline.

```sh
backend/.venv/bin/python -m benchmark.persona.run --panel --output "$out" --label old --providers openai --usd 2
backend/.venv/bin/python -m benchmark.persona.run --panel --output "$out" --label new --providers openai --personas echo_ai_assistant --usd 2
backend/.venv/bin/python -m benchmark.persona.panel "$out" old new --target echo_ai_assistant
```

Give reviewers only the appropriate form under `panel-4101-direct`. Retain
`private.json` for decoding by code. Use separate raters or sessions across
tasks and versions to avoid revealing the repeated controls. The same seed
with `--reverse` swaps the pair positions for a second reviewer. Record reasons
before revealing any identities. For each model and reviewer, report separately:

1. **Choice**. For each question choose whom to keep talking with (A–D in list
   order, ALL for no preference, NONE for nobody). Count all trials. Shuffle
   labels independently per question.
2. **Recognition**. Read four speakers' anonymous replies to four topics.
   In the new topics, assign each query to A–D in reference order or X for
   insufficient evidence. Letters may repeat. No names, punctuation, persona
   descriptions or constraints are supplied. Both folds are tested.
   Use `decode_match` to report correct guesses per actual speaker, mistaken
   attributions from other speakers and abstentions. Keep X in the denominator.
3. **Paired conversations**. Each side has its own full history. Rate naturalness
   and willingness to continue independently (A, B or T for a tie). For each
   side mark explicit requests respected or violated, or N/A when none apply.
   Check H09 for coherent updates, H10 for listening without advice or questions,
   H11 for waiting and then giving only an accurate, short announcement.
   Keep the three dialogues separate from single-turn rates. Never reward an
   exaggerated voice for failing a task.

Report sample counts and judge disagreement. The same controls and repeated
judgments are correlated. A model judge is a proxy, not a human preference
study. Do not tune to the holdout or count its constraints as personality cues.

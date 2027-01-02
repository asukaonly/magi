# Text-to-speech service

[Product Configuration Guide](../product-configuration-guide.md)

`speech.tts` selects `local` (the service machine) or `remote`, independently of
ASR and chat model selection. New configurations default to `voxcpm2-8bit`, no
reference recording or description, and seed 42. Existing explicit selections
are preserved. Automatic reading remains off. Model selection groups **VoxCPM2**
and **MOSS TTS Nano (trial)** under Recommended; Qwen3 CustomVoice, MOSS TTS Local
Transformer 1.5, MeloTTS and Kokoro are under More models. Recommendation reflects
the user's listening preference and local measurements, not packaged acceptance
on every platform. The four MLX adapters require an Apple Silicon service host.
Other hosts can use the ONNX models or an explicitly configured speech service;
there is no silent fallback or automatic model download.

Provider `services.tts` owns enablement, protocol (`openai`, `minimax`, `dashscope`,
`openai_compatible`), endpoint, credentials and timeout (1–180 seconds).
Model/voice/expression settings belong to `speech.tts`. The model page links to
Service Connections for online or self-hosted speech. Self-hosted connections use
an explicit OpenAI-compatible `/audio/speech` complete-WAV contract, manual model
and voice IDs, and an optional key. Enter a speech URL on a built-in account.
A custom account can use its own configured URL. A different self-hosted speech
endpoint receives only its dedicated key, if set. Switching speech protocols or
their default endpoints requires a fresh credential when an existing key would
otherwise be reused. The endpoint is reached from the **service
host**, including its loopback address. Private/loopback HTTP is permitted only
for this explicit protocol; public endpoints require HTTPS. These connections
bypass the general proxy and do not inherit OpenAI's official model catalog or
cloning capabilities. Native GPT-SoVITS/IndexTTS servers need an adapter exposing
that protocol; entering their unrelated API URL is insufficient.

## Local models and voice settings

The catalog describes a small set of concrete capabilities. The page only shows
controls supported by that model; it does not offer arbitrary JSON, pretend all
models have the same voice IDs, or apply a universal speed/temperature slider.
A named voice preset is a model-scoped recipe of voice, speed (when supported),
description, reference recording and seed. It is saved with the page's Save
operation, not a new resource framework or a transferable speaker identity.
Switching models resets incompatible current options and retains saved recipes.
Preview uses the current draft without saving it.

| Model / pinned conversion | Retained download | Voice controls |
| --- | ---: | --- |
| [VoxCPM2 8-bit](https://huggingface.co/mlx-community/VoxCPM2-8bit) | 3,225,463,846 bytes | Optional voice description and reference audio; seed; no numeric speed |
| [MOSS TTS Nano](https://huggingface.co/mlx-community/MOSS-TTS-Nano-100M) | 329,460,534 bytes including Nano codec | Reference audio required; seed; trial label because numeric pronunciation needs listening review |
| [Qwen3-TTS CustomVoice 8-bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit) | 3,080,140,019 bytes including speech tokenizer | Nine built-in voices, expression instructions and seed; this CustomVoice adapter does not accept reference audio |
| [MOSS TTS Local Transformer 1.5 4-bit](https://huggingface.co/mlx-community/MOSS-TTS-Local-Transformer-v1.5-4bit) | 6,868,926,461 bytes including v2 bf16 codec | Optional reference audio and seed; no generic expression/speed controls |
| MeloTTS Chinese/English | 177,481,452 bytes | One voice, speed 0.5–2 |
| Kokoro multilingual | 401,238,752 bytes | Built-in Chinese/English voices, speed 0.5–2 |

All four new converted model cards and both companion codec cards declare
Apache-2.0 (checked 2026-10-29). The [Nano codec](https://huggingface.co/mlx-community/MOSS-Audio-Tokenizer-Nano)
and [v2 bf16 codec](https://huggingface.co/mlx-community/MOSS-Audio-Tokenizer-v2-bf16)
have separately pinned revisions, sizes and hashes. The manifests in
`backend/src/magi/speech/tts/*-manifest.json` are the retained-resource inventory:
model/tokenizer/codec files plus available README/license notices. Demo recordings,
remote Python code and redundant weight formats are excluded. Model-card licensing
is evidence of declared terms, not a complete training-data or binary redistribution
audit. New bundled runtime redistribution still requires release review.

“Use an existing model directory” validates the complete pinned package on the
service machine and reads it in place. It never copies, adopts or deletes those
files. A separate codec directory is optional for the two MOSS models; otherwise
it is expected under `codec/`. This is deliberately restricted to the listed
converted versions: arbitrary architectures, custom checkpoints and fine-tunes
must use a supported self-hosted server. Directory inspection and inference both
check content hashes; a filename or model name alone is insufficient.

Reference audio is uploaded through authenticated `POST /references`: PCM16 WAV,
3–20 seconds, at most 2 MiB, with at most 32 recordings. It stays in the service's
private `data/speech/voices` directory under a content hash; no server filepath or
public audio URL is accepted. Recordings and named recipes are configuration
assets, retained with settings when chat/memory data is cleared. Delete recordings
from their management entry after removing saved/current preset references and
ending active synthesis. Deleting a recipe does not silently delete a shared
recording. Reference audio is used only by the selected local model; this change
does not enroll or upload cloned voices to remote providers.

The UI follows the practical separation seen in [AllTalk's engine-specific
settings](https://github.com/erew123/alltalk_tts/wiki/AllTalk-V2-QuickStart-Guide)
and [TTS-WebUI's per-engine extensions](https://github.com/rsxdalv/TTS-WebUI), while
keeping only capabilities Magi actually supports. VoxCPM2's [official voice design
and cloning guide](https://openbmb.cn/docs/guides/voxcpm/voxcpm-2) distinguishes voice
description from reference conditioning. A fixed seed is reproducible sampling,
not a guarantee of identical speaker identity across different text.

For source installations, run the standard dependency installer, then restart
the service. It installs `backend[dev]` with the SDK into the repository's
root `.venv`; this is the same interpreter used by development launchers.
For a manually managed service, install `backend` with the SDK using
that service's own Python interpreter. ASR and Melo inference use the required
`sherpa-onnx==1.13.8` dependency. Kokoro uses the existing ONNX Runtime,
`kaldifst==1.8.1` and `espeakng-loader==0.2.4`; Markdown cleaning uses
`markdown-it-py==4.0.0`.
Apple Silicon additionally installs `mlx-audio==0.6.2`, its `mlx==0.32.4`
runtime, `transformers==5.25.0` and `soundfile==0.14.0`. Imports are lazy during
normal service startup, but packaging checks all four adapter APIs and includes
native MLX/SoundFile resources. Weights remain separate explicit downloads.
Embedding and reranking share the Python ONNX Runtime and tokenizer libraries;
ASR and Melo share sherpa-onnx and its companion native runtime. Both inference
stacks ship with every service bundle and are updated with the application.
They are not dynamically installed when a user enables a feature.
The sidecar builder checks native API imports before building and runs the
packaged worker's `--check-inference-runtime` after freezing, before staging it.
The latter also performs an English phoneme conversion, so importing a loader
without its shared library or language data is not accepted as a working runtime.
Missing or unloadable engines fail the build. These checks do not load models or
prove inference/playback quality; model weights remain an explicit user download.
Windows x64 wheels exist; a wheel listing is not packaged validation.

The Kokoro manifest pins `csukuangfj/kokoro-multi-lang-v1_0` revision
`f7b96bb6bef5c5da4d3aa4f4e0498fbbf62dc78b` and SHA-256/length for all 376 retained
files (401,238,752 bytes). Downloads are staged and verified before activation;
first model load verifies every file again. The Melo manifest pins
`csukuangfj/vits-melo-tts-zh_en` revision `a0d5c6a264c0ef92d70d8661d8cc502d79627cd6`:
8 files, 177,481,452 bytes (FP32 ONNX, tokens, lexicon, date/phone/number FSTs,
README and MIT LICENSE). These bytes were checked against upstream Git blobs/LFS
hashes on 2026-10-07. Unused CppJieba dictionaries, heteronym rules and the int8
alternative are excluded. The actual production downloader and inference were
tested using only this retained set. No executable model download or
remote model code is used. Model resources stay on the service host.

License evidence checked on 2026-10-02:

| Component | Source and declared license | Distribution boundary |
| --- | --- | --- |
| Kokoro ONNX, voices, tokens, lexicons and FST package | [Pinned maintainer package](https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0/tree/f7b96bb6bef5c5da4d3aa4f4e0498fbbf62dc78b), root LICENSE Apache-2.0 | No per-file source revision for generated lexicons/FSTs. Do not claim a fully audited redistributable bundle. |
| Melo ONNX, tokens, lexicon and FST package | [Pinned sherpa maintainer conversion](https://huggingface.co/csukuangfj/vits-melo-tts-zh_en/tree/a0d5c6a264c0ef92d70d8661d8cc502d79627cd6), root LICENSE MIT, copyright MyShell.ai | License and model provenance checked on 2026-10-07. Preserve the notice; model-card licensing does not establish every training-data right. |
| eSpeak NG data | [Upstream COPYING](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING), GPL-3.0 | The package Apache license does not override companion resources. Preserve source/license obligations before redistribution. |
| CppJieba dictionary | [Upstream license](https://github.com/yanyiwu/cppjieba/blob/master/LICENSE), MIT | Retained from upstream; current sherpa no longer needs the old `dict_dir` argument. |
| sherpa-onnx / sherpa-onnx-core 1.13.8 | [Official runtime](https://github.com/k2-fsa/sherpa-onnx), Apache-2.0 project with third-party dependencies | Bundled runtime; transitive binary/data licensing requires review for a release bundle. |
| kaldifst 1.8.1 | [Official runtime](https://github.com/k2-fsa/kaldifst), Apache-2.0; wheel includes LICENSE | Added for Kokoro's existing pinned date/phone/number FSTs. Native macOS, Linux and Windows wheels are available; only macOS was executed for this change. |
| espeakng-loader 0.2.4 | [Loader license](https://github.com/thewh1teagle/espeakng-loader/blob/main/LICENSE), MIT; bundled eSpeak NG 1.52.0 binary/data are GPL-3.0-or-later | Checked 2026-10-12. The wheel's metadata omits a license field and does not include license text. Its upstream MIT license does not replace the eSpeak source/license obligations; this remains a release redistribution check. |

Historical Kokoro verification on Apple Silicon produced valid 24 kHz WAVs for
Chinese, English and mixed input: initial load
plus Chinese took 2.82 s, English 1.06 s and mixed text 2.98 s in one run. These
are examples, not p95 measurements or a listening assessment. No remote provider
was called without a configured credential. Those Kokoro timings are historical,
not acceptance results for every subsequent build.

Existing ONNX and remote adapters (verification dates retained below):

| Model / service | User controls | Validation and limits |
| --- | --- | --- |
| MeloTTS Chinese/English | One female voice, speed 0.5–2 | Actual download, 44.1 kHz WAV, model switching and muted Chromium playback passed on Apple Silicon. English is limited to the bundled lexicon; see [sherpa usage](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html). |
| Kokoro | Preset Chinese/English voices, speed 0.5–2 | Existing resources and 24 kHz inference rechecked. Remains available under More models. |
| MiniMax speech-2.8-hd / turbo | Presets or provider voice ID, speed 0.5–2, seven explicit emotions | Native `/v1/t2a_v2`, non-streaming hex WAV, bounded response. [Official API](https://platform.minimax.io/docs/api-reference/speech-t2a-http). Contract/error tests passed; no MiniMax credential available for a live call. |
| DashScope qwen3-tts-flash / instruct-flash | Preset or model-compatible voice ID; instructions only for instruct-flash | Native multimodal-generation API, complete OSS WAV. No numeric speed control. [Official API](https://help.aliyun.com/zh/model-studio/qwen-tts-api). Flash + Cherry passed a real call using an existing configured key; instruct-flash remains contract-tested. New Qwen-Audio/CosyVoice endpoints are not implicitly supported. |
| OpenAI / compatible | Official endpoint: documented models/voices, speed 0.25–4, instructions only for gpt-4o-mini-tts. Other endpoints: manual model/voice IDs, basic WAV protocol, speed 0.5–2 | [Official speech API](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create). A compatible endpoint does not inherit OpenAI's advertised voice catalog or cloning capabilities. |

Preset voices require no reference audio. A provider voice ID is scoped to its
connection and model; switching models resets incompatible voice/expression
values. Remote voice enrollment/upload is not implemented; local reference recordings are described above. IndexTTS
remains an advanced self-hosted candidate, absent from available choices until
its serving contract, resource/license chain and target hardware are accepted.
Do not ship its separate PyTorch stack as an untested default download.

Authenticated API prefix: `/api/speech/tts`. Settings GET/PUT uses a revision;
model GET/DELETE and download POST/cancel POST accept `model_id` and manage the
corresponding pinned package. Settings returns model choices with status, voices,
resource size, supported controls and private reference metadata; it never returns provider credentials.
POST `models/inspect` verifies an external directory. POST `references` uploads a
recording; DELETE `references/{reference_id}` rejects references still in use.
These routes are in the Python public-router allowlist and remain authenticated.
POST `syntheses` takes a UUID `request_id` and a source: either `{kind: "text",
text: "..."}` or `{kind: "message", session_id, message_id, revision}`. Message
revision is SHA-256 of exact displayed UTF-8 content. Only final assistant
messages and final rhythm segments are readable. Text previews may include
`preview_settings`; the server validates and freezes that draft without saving.
Message reads cannot override saved settings. Request identity includes the draft,
so reusing an ID with different preview settings returns conflict.

Creation freezes configuration and returns a receipt without generating or
playing audio. POST `syntheses/{job_id}/segments/{seq}` admits the next segment;
GET the job until `ready_segments > seq`, then GET that segment's complete WAV.
This pull protocol gives callers explicit prefetch/pause control. GET
`syntheses/by-request/{request_id}` reconciles uncertain requests. POST either
`syntheses/{job_id}/cancel` or `syntheses/by-request/{request_id}/cancel` cancels
work; the latter seals even a request that has not yet arrived. Generated clips
can be passed directly to `AudioDeliveryRouter` without invoking TTS again.
There is no desktop Channel, Home Assistant integration or public audio URL.

Text is limited to 4096 Unicode code points and segments to 200. Segment budgets
scale with speed: `min(200, 140 × speed)` for other adapters and
`min(200, 80 × speed)` for Melo and the four MLX adapters, with a 25-character minimum.
These conservative text budgets do not replace validation of the actual WAV. Code fences,
tables, HTML and naked URLs are omitted. Empty readable content fails explicitly.
Melo synthesizes each bounded segment in one inference call. Its sherpa frontend
treats commas as sentence boundaries, so `max_num_sentences=1` would independently
generate and concatenate clauses inside the same WAV, losing continuous prosody.
Melo therefore uses `max_num_sentences=0` inside the existing external text budget;
it does not synthesize an unbounded message. Each complete Melo clip gets one
uniform peak adjustment (target 0.95, amplification capped at 8x) and 12 ms fades
only at its outer edges. No per-clause leveling or inserted silence is applied.
Stopping playback remains immediate; service cancellation discards the current
segment after its in-flight native inference returns, without publishing it or
starting another segment. Remote output processing is unchanged.

MLX adapters also keep a bounded segment in one generation context and return
only complete WAVs. The MOSS Nano adapter disables its second clause splitter
within that external text budget. Multi-channel output is averaged to mono, never
flattened; only over-range clips are attenuated with a single gain. Token-limit,
non-finite, oversized or inconsistent-format output fails explicitly. There is
one cached local model and bounded MLX cache allocation. Native generation cannot
be interrupted mid-kernel: cancellation discards its result after the bounded
call returns and retains the inference lock until then. This is distinct from
immediate desktop playback stop and prevents overlapping models after cancel.

Real service-path validation on 2026-10-29 used an M3 Max with 64 GB memory and
Python 3.13.5, network-disabled model loading and the pinned external directories.
All four MLX adapters generated Chinese, English and mixed text (12 complete WAVs).
Cold Chinese generation took 6.17 s (VoxCPM2), 2.73 s (Nano), 6.26 s (Qwen) and
7.96 s (MOSS Local); warm short-text real-time factors were 0.66–0.68, 0.14,
0.26 and 0.32–0.34 respectively. These are individual short probes, not latency
percentiles or human pronunciation acceptance. The UI's earlier benchmark peak
memory hints include the model working set; the new probe's process RSS does not
measure all Metal allocations and must not replace them. Fresh PyInstaller bundles,
Windows/Linux hosts and LAN/TLS/provider authentication were not validated by
these source-runtime probes. A real MLX Audio 0.6.2 loopback server did accept
Magi's self-hosted request and returned a valid 48 kHz mono WAV (291,900 bytes).
That server was installed only for validation, with `webrtcvad-wheels==2.0.14`
because its optional `webrtcvad` source build failed on Python 3.13; it is not a
new Magi production dependency. No commercial provider credential was used.
VoxCPM2 also passed three additional reference-plus-description probes. Real
muted Chrome playback passed three sequential segments, bounded prefetch,
pause/resume and stop; local stop was observed in 36 ms and server cancellation
in 1.30 s in that run. Browser control evidence is not a listening assessment.

Kokoro also keeps commas and mixed-language runs in the same inference context.
Its sherpa-onnx 1.13.8 frontend independently generates Chinese runs and explicitly
ignores `max_num_sentences`, so changing that parameter cannot provide continuity.
The Kokoro-specific Python adapter therefore runs the **same verified ONNX model
and voice weights** directly with two CPU threads. It reuses the pinned Chinese
lexicon and FST normalizers, supplies Chinese lexical word boundaries with the
existing Jieba dependency, and converts English through eSpeak NG. Punctuation
is retained, spaces separate words and follow punctuation, and style selection
uses row `phoneme_count - 1`, matching the official Kokoro pipeline. The canonical
Chinese regression fixture was independently compared against Misaki 0.9.4;
Misaki is not a runtime dependency (its published package excludes Python 3.13).
This replaces Kokoro's adapter, without changing the shared sherpa dependency,
ASR, Melo, provider protocols or playback ownership.

External text budgets still apply. A second bound limits each Kokoro invocation
to 508 phonemes plus two padding tokens; overflow splits at punctuation, then
word boundaries, without dropping remaining tokens. Only outer quiet padding
is trimmed, retaining 80 ms on each side with 5 ms edge fades. Inner pauses and
speech amplitudes remain untouched; sherpa's blanket 0.2 silence compression is
not applied. Clips are never amplified or normalized per clause. A whole clip
is attenuated only if its peak exceeds PCM's range. Cancellation checks before
and after each native invocation discard the entire cancelled result; an
in-flight invocation cannot be interrupted. The complete-WAV, bounded-prefetch
and stale-session isolation contracts remain unchanged.
WAVs obey the SDK's 2 MiB/60-second limit. Audio expires after 10 minutes; access
then returns 410 without regeneration. Expired assets are removed on the next
service access/start, receipts remain a further 24 hours for deduplication, and
full content clear removes both immediately. Bounds: 128 receipts, four admitted
inference calls and 64 MiB WAVs. Restarted incomplete jobs report `unknown`;
callers must never automatically retry paid work.

Remote synthesis and model download use the configured Magi network proxy;
ambient proxy environment variables are not an additional configuration source.
Remote responses must end before a WAV is published. Streaming RIFF length
sentinels are finalized from the fully received bounded body, then the same SDK
validator checks the complete file. A real DashScope call exposed the paired
RIFF/data placeholders `0x7fffffbf` / `0x7fffff9b`: only that adapter finalizes this
known pair after the complete download, retaining the same byte/duration/alignment
checks. OSS reads accept only the explicit DashScope result hosts, upgrade HTTP
to HTTPS, never redirect and never forward the API key. Network ambiguity is
surfaced without retry.

## Desktop operation

1. In Settings → Model Settings → Model Selection → Speech Synthesis, select a model, download it if needed,
   adjust the available voice controls, and save. Missing inference dependencies indicate an
   incomplete installation; installing the model does not install Python packages.
2. For remote speech, enable TTS under Service Connections, choose the protocol
   and configure the key/endpoint/timeout. MiniMax and DashScope use their native
   default endpoints when the override is empty; they do not reuse a chat-only
   endpoint. Select a model from that saved connection in Speech Synthesis.
3. Preview uses the current draft and the same synthesis/player path as message
   reading, without saving. Save alone changes the persistent selection. The text
   starts in the UI language; a user-edited preview text survives model changes.
   Single-voice models display a description; unsupported controls are absent.
   Expression controls are collapsed. Active playback and unsettled failures stay
   beside Preview; benign completion/stopping leaves no permanent status label.
   Remote preview names its destination and possible cost. There is no silent
   local-to-remote fallback.
4. The speaker action on a completed assistant message reads that exact visible
   revision. The chat toolbar controls pause, resume and stop while speech is
   generating, playing or paused; it disappears after completion or a confirmed
   stop. Failures and pending or unconfirmed server cancellation remain visible.
   Automatic reading lives in **Voice & Devices → Speech playback**,
   defaults off, and applies only to new completed replies to this client's
   locally submitted turns in the active chat. This device preference saves and
   takes effect immediately, independently of the service's model-selection save.
   Changing it stops current chat speech and never backfills earlier replies.

Recording preempts reading, and recording completion does not resume it.
Automatic speech skips recording/manual playback and replaces previous automatic
speech. History recovery, duplicate notifications, reconnects and another
client's turns do not trigger reading. Changing conversation, disconnecting,
deleting/revising the source, or clearing content stops playback and cancels the
request. A failed or uncertain cancellation is shown separately from local stop.
Automatic playback may still require activation in a packaged WebView; a blocked
attempt shows a failure and never silently schedules later playback.

There are six adapted local models, so model installation/status/voices
are part of this TTS service rather than a generic model-resource center. A cached
model may be removed even while selected if it has no pending synthesis; the
selection then becomes explicitly unconfigured until downloaded again. This
allows repair without first configuring a remote provider. Active inference or
pending receipts for that model prevent removal. Only one local engine is kept
loaded; changing models releases the previous engine rather than caching both.

## Integration boundaries

ASR and TTS can share audio I/O and provider/config infrastructure without sharing
selection or generation state. When integrating independently developed changes,
review these shared files together and regenerate contracts from production:

| Boundary | Shared files |
| --- | --- |
| Dependencies and packaging | `backend/pyproject.toml`, `backend/src/magi/utils/sidecar_build.py`, `backend/.importlinter`, `.github/workflows/release.yml`, `frontend/package.json`, `frontend/package-lock.json` |
| Configuration and API exposure | `backend/src/magi/config/models.py`, `backend/src/magi/api/routers/config_schemas.py`, `config_response_builders.py`, `routers/__init__.py`, `backend/src/magi/api/routes.py`, `contracts/api/gateway_routes.json` |
| Contract export | `scripts/export-frontend-contracts.py`, `frontend/scripts/generate-api-contracts.mjs`, `contracts/api/frontend-config*.json`, `frontend/src/api/generated/config-*`, `frontend/src/api/modules/config.ts` |
| Settings and translations | `SettingsPreferencesSection.tsx`, `LLMProviderConfigurationSection.tsx`, `llm-form-state.ts`, both `frontend/src/i18n/locales/{en,zh-CN}/app.json` |
| Chat, focus and lifecycle | `frontend/src/pages/Chat.tsx`, `useChatComposerController.ts`, `useChatSendMessage.ts`, `useChatInlineSkillSend.ts`, `TranscriptHeaderActions.tsx`, `frontend/src/lib/audio/{player,focus}.ts`, `frontend/src/realtime/provider.tsx`, `backend/src/magi/api/routers/memory/overview_routes.py` |
| Visible message reads | `backend/src/magi/core/chat_read_models.py`, `backend/src/magi/chat/read_ports.py`, `backend/src/magi/chat/storage/relational_reader.py`, `chat-storage/src/magi_chat_storage/relational_read/history_operations.py` |

New dependency pins are `markdown-it-py==4.0.0` and required
`sherpa-onnx==1.13.8` (its runtime package is `sherpa-onnx-core==1.13.8`). Review
also updates Axios to `^1.20.0` (locked at `1.20.0`) and indirect build dependencies
`brace-expansion` to `2.1.7` / `5.0.12` and `fast-uri` to `3.1.8` to pass the
existing dependency security gates. SDK remains `>=0.2.2,<0.3.0`; plugin contract fixtures
were refreshed to the inherited SDK version. TTS-specific contracts and UI live
in separate files. The top-level `SpeechSettings` owns independent `asr` and `tts`
selections. The October 7 model/settings changes add no inference dependency;
Melo uses the existing sherpa VITS API and remote adapters use existing HTTPX.
Additional shared edits are `SettingsContent.tsx`, `form-fields.tsx`,
`config-forms/fields.tsx` (optional group labels), and onboarding's TTS connection
cloning. ASR's selection, inference and routes are unchanged.

The October 12 Kokoro continuity change additionally touches shared dependency
and packaging files: `backend/pyproject.toml`,
`backend/src/magi/utils/inference_runtime.py`,
`backend/src/magi/utils/sidecar_build.py`, and their runtime tests. It pins
`kaldifst==1.8.1` and `espeakng-loader==0.2.4`; existing ONNX Runtime and Jieba
dependencies are reused. No public API, generated contract or frontend file
changes. Existing model downloads remain valid; source installations must
install the updated backend dependencies and restart the service.

The October 29 catalog/preset change additionally updates shared configuration
and generation boundaries: `config/models.py`, `config/tts.py`, `api/routes.py`,
`bootstrap/speech_runtime.py`, both frontend contract generators and config
contracts/types, `api/modules/config.ts`, `TTSProviderFields.tsx`, and both locale
files. Dependency/packaging files above add Apple Silicon-only
`mlx-audio==0.6.2` (which pins `mlx==0.32.4`), `transformers==5.25.0` and
`soundfile==0.14.0`. No frontend dependency, Rust/native route, audio focus,
ASR inference, plugin delivery interface or existing ONNX version changed.

Validation for the 2026-10-29 change: 223 related backend speech, delivery,
route and packaging tests passed; the final reference-store repair/atomic-write
regression run passed 19 focused tests. Twelve optional real Kokoro/Melo cases
were skipped because their resource-path opt-in was not supplied for this run.
Frontend `npm run check:full` passed (280 files, 2,557 tests, static checks,
contract regeneration, bilingual key checks and production build). The actual
settings component was inspected in Chinese and English; real reference upload,
preset save/reload and a 390 px layout passed against the isolated API. The
local/remote inference and playback evidence above is separate from these tests.

## Reproducing local validation

The continuity regression suites are `backend/tests/speech/test_tts_continuity.py`
and `backend/tests/speech/test_kokoro_continuity.py`.
Set `MAGI_TTS_TEST_MODELS` to an existing TTS models directory (the parent of
`vits-melo-tts-zh_en` and `kokoro-multi-lang-v1_0`) to also run real-model cases.
They verify a single native generation at speeds 0.5, 1 and 2, canonical Chinese
phonemes, mixed input, dates/phone numbers and complete 24/44.1 kHz WAVs. Without
that explicit resource path, real-model cases are skipped; boundary, gain,
padding, input validation and cancellation tests remain self-contained.

Run `python scripts/probe-kokoro-continuity.py TTS_MODELS_DIR OUTPUT_DIR` for actual
before/after WAVs and `comparison.json`. It compares the previous sherpa clause
configuration against the production adapter using identical model assets,
voices, texts and speed. It includes four Chinese voices, English, mixed text,
a long sentence and an optional Melo sample. Metrics describe duration, native
batches, peak, RMS, clipping and inference time, not subjective naturalness.
Listening on 2026-10-12 accepted the canonical sentence after correcting both
punctuation context and word spacing; earlier prototypes introduced pauses
inside a word or between words and were rejected. Acceptance of that sentence
does not establish every voice/text combination. No default voice was changed.

Timbre is a separate acceptance criterion from continuity. The upstream
[voice card](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) grades
all v1.0 Mandarin voices D overall based on estimated training-data quality and
quantity; this is the author's assessment, not an independent listening score.
Changing punctuation handling does not replace those voice weights. Compare
alternative preset voices and Melo on the same text before changing defaults.

Validation for the 2026-10-12 continuity change: 188 backend speech and
packaging/runtime tests passed, including real Kokoro/Melo inference, the
510-token input limit and cancellation after an actual native invocation.
Frontend `npm run check:full` passed (266 files, 2,448 tests, static/contract/i18n
checks and production build). Seven real before/after pairs covered four Chinese
voices, English, mixed text and a long sentence; all produced complete 24 kHz
WAVs without clipped samples. The canonical Chinese sentence changed from three
native calls to one, mixed text from four to one and the long sentence from five
to one. A minimal PyInstaller executable on Apple Silicon loaded the new native
dependencies and synthesized mixed Chinese/English successfully. This does not
validate the complete Magi installer, packaged WebView playback, Windows/Linux
execution, or resolve the redistribution checks above.

Validation for the 2026-10-07 model/settings change: 188 backend speech,
configuration and packaging/runtime tests passed; frontend `npm run check:full`
passed (265 files, 2,440 tests plus static/contract/i18n checks and production
build). Existing build chunk-size and FastAPI test-client deprecation warnings
remain. Real Melo download and inference, Kokoro/Melo switching, and draft
preview through the real settings component passed. The component was checked
in Chinese and English and at 360 px width without horizontal overflow.
Muted Chromium verified three ordered segments, bounded prefetch, pause and
local stop/server cancellation; this is not an audible-speaker or packaged
WebView acceptance test. A real DashScope Flash/Cherry call returned a validated
24 kHz WAV after the adapter finalized the observed length placeholders. These
checks do not verify MiniMax credentials, DashScope Instruct output, fresh
OpenAI access, voice enrollment, IndexTTS, Windows packages or human voice quality.

With the backend dependencies installed, `python scripts/probe-tts.py MODEL_DIR
OUTPUT_DIR` verifies the pinned model resources and synthesizes 20 Chinese,
10 English and 10 mixed/numeric/date samples. Each output is a complete WAV;
`results.json` records text, timing, real-time factor, process peak RSS and a
pending human-listening review. Set `--model-id` when the directory basename is
not the catalog ID. `--codec-dir`, `--reference` and `--description` supply the
model-specific options. `--quick` runs one Chinese, English and mixed sample;
MOSS Nano always needs a reference recording. Process RSS is platform-specific
and does not include every Metal allocation. File
validity and generation latency do not establish pronunciation or naturalness.

For real browser playback, run the same command with `--serve`, then from
`frontend/` run `node scripts/probe-tts.mjs [PLAYWRIGHT_PACKAGE_PATH]
[BROWSER_CHANNEL]`. This isolated loopback probe uses the production filtered
router, local engine, controller and player; it checks sequential playback,
pause admission, bounded prefetch and separate local-stop/server-cancel outcomes.
The temporary API binds only to loopback and is not the production gateway
authentication boundary. Chromium output is muted, so this probe does not verify
audibility, speaker hardware, automatic activation in WKWebView/WebView2, or
packaged application behavior. Exit the temporary server after the probe.

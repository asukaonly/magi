<p align="center">
  <img src="./frontend/src/assets/magi-mark.svg" alt="Magi" width="96">
</p>

<h1 align="center">Magi</h1>

<p align="center">
  <em>Turn time into context</em>
</p>

<p align="center">
  <a href="https://github.com/asukaonly/magi/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-2f3b4d" alt="License"></a>
  <a href="https://github.com/asukaonly/magi/releases"><img src="https://img.shields.io/github/v/release/asukaonly/magi" alt="Release"></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows-black" alt="Platform">
  <img src="https://img.shields.io/badge/status-beta-2d7ff9" alt="Beta">
</p>

<p align="center">
  Language: English | <a href="./README.zh-CN.md">简体中文</a>
</p>

---

<p align="center">
  <img src="./docs/assets/hero.png" alt="Magi desktop app" width="100%">
</p>

Magi is a local-first desktop agent for work that does not fit inside one chat window.

It can chat, use tools, run background tasks, and remember useful context over time. With your permission, Magi connects conversations, calendars, browsing history, git activity, music, photos, and other local signals into a timeline you can search, question, correct, and clear.

## Beyond a Single Chat

The awkward part of most AI tools is what happens after the first answer.

You come back to the same project next week. You change your mind about a preference. You correct something the model guessed wrong. A habit only becomes visible after it repeats a few times. Magi is built for that in-between space: what happened before, what changed, what still matters, and what should no longer be used.

- **It can keep working** - Magi can answer, use tools, ask for permission, recover from interruptions, and move long-running work into the background.
- **Memory has evidence** - Stored context is tied back to conversations and authorized local sources, so you can inspect where it came from.
- **The timeline comes first** - Events are kept as a history you can search and revisit before they become long-term memory.
- **You can correct the record** - Weak inferences can be edited or removed; unwanted memories can be deleted.
- **Local by default** - App and runtime data stay under `~/.magi`; data only leaves during model calls or actions you configure.
- **It does not reset every turn** - Persona profiles, relationship depth, and natural reply rhythm help Magi feel less like a stateless command box.

## From Timeline to Memory

Magi keeps the order simple: preserve what happened first, then distill what is worth carrying forward. That makes memory reviewable instead of magical.

```mermaid
flowchart LR
  S[Authorized signals]
  T[Timeline]
  M[Inspectable memory]
  A[Magi agent]
  R[Replies, tools, and tasks]
  C[Review, correct, or delete]

  S --> T
  T --> M
  M --> A
  A --> R
  R --> T
  C --> M
```

The flow is simple:

1. **Signals become a timeline**: conversations and authorized plugin events are normalized into a history you can search and revisit.
2. **The timeline becomes memory**: useful facts, patterns, experiences, and corrections are distilled into long-term context.
3. **Memory guides future work**: when Magi replies, plans, or executes tasks, it can retrieve relevant context instead of relying only on the current window.
4. **You stay in control**: memory is not a black box; you can review, edit, delete, and clear it.

All data sources connect through one unified plugin architecture. Magi only sees what you authorize, and it forgets what you delete.

## Main Features

### Chat With Long-Term Context

Chat across local workspaces, managed attachments, tools, and long-term memory. Magi can bring in relevant context when it matters instead of starting from a blank slate every time.

<details>
<summary>View screenshot</summary>

<p align="center">
  <img src="./docs/assets/chat_with_memory.png" alt="Magi chat workspace screenshot" width="100%">
</p>

</details>

### Timeline

Turn conversations and authorized plugin events into a searchable personal timeline, with natural-language queries and context drawers for source details.

### Inspectable Memory

Review what Magi has remembered, see where it came from, correct weak inferences, and remove memories you do not want to keep.

<details>
<summary>View screenshots</summary>

<p align="center">
  <img src="./docs/assets/memory_console_event.png" alt="Event memory" width="100%">
</p>

<p align="center">
  <img src="./docs/assets/memory_console_knowledge.png" alt="Knowledge memory" width="100%">
</p>

</details>

### Persona And Natural Rhythm

Persona profiles, conversation modes, relationship depth, and dynamic state. Long replies can be split into multiple chat bubbles so the interaction feels more like an ongoing exchange than a one-off report.

<details>
<summary>View screenshot</summary>

<p align="center">
  <img src="./docs/assets/natural_reply.png" alt="Natural Rhythm" width="100%">
</p>

</details>

### Tasks And Run Control

Run one-off or scheduled agent work with visible status. You can interrupt runs, steer them, handle permission requests, or move long jobs into the background.

<details>
<summary>View screenshots</summary>

<p align="center">
  <img src="./docs/assets/schedule_task.png" alt="Scheduled task" width="100%">
</p>

<p align="center">
  <img src="./docs/assets/schedule_task_status.png" alt="Scheduled task status" width="100%">
</p>

</details>

### Plugins And External Capabilities

Install, enable, and configure plugins for local data sources, tools, and external channels. MCP servers and channels such as Telegram can plug into the same runtime.

Most installable plugins live in the companion repository [magi-plugins](https://github.com/asukaonly/magi-plugins). This repository contains the desktop app, agent runtime, gateway, frontend, backend, and plugin platform.

<details>
<summary>View screenshot</summary>

<p align="center">
  <img src="./docs/assets/plugin.png" alt="Plugin marketplace" width="100%">
</p>

</details>

## Privacy And Data

Magi is designed to be local-first:

- **Application data stays local**: on macOS/Linux it lives under `~/.magi/`; on Windows under `%USERPROFILE%\.magi`. Full-content diagnostic logging is disabled by default and only records full prompts/replies when explicitly enabled in Settings for troubleshooting.
- **Explicit outbound network boundaries**: chat and retrieved context are sent only to the model providers you configure (OpenAI, Anthropic, DashScope, local Ollama, etc.) or when you invoke network tools. Optional ambient lookups (host IP city estimation via `ipapi.co` and manual-entry weather via Open-Meteo) are **off by default** and follow your configured network proxy when enabled.
- **Workspace-scoped permission tiers**: file reads and writes inside the active workspace stay low-friction (`low`/`medium` risk under the default policy), while writes/edits outside the active workspace require confirmation (`high` risk) and sensitive user paths (`~/.magi`, SSH/cloud credentials, shell profiles, LaunchAgents, `.env`) are escalated as destructive. Web fetch blocks localhost and private-network targets (failing closed on DNS errors when proxied) unless you explicitly allowlist trusted hosts/IP ranges.
- **Network tools use configured providers**: weather uses keyless Open-Meteo by default with QWeather available for users who prefer it, while web search defaults to keyless DuckDuckGo and can use Brave, Tavily, Perplexity, or a user-hosted SearXNG instance when configured. Search and fetch results are cached briefly in memory to reduce duplicate requests. DuckDuckGo availability depends on the user's network and anti-bot checks; app network proxy settings are opt-in.
- **Memory can be deleted**: all stored memories can be reviewed and cleared from the memory workbench

If you want to fully wipe Magi data, deleting the directory above is enough.

## Memory evaluation

A reproducible offline journey imports 57 synthetic browser, calendar and photo records dated across 103 days. The chat memory tool recovered every required source for all 7 questions that named the subject. On two questions phrased in different words, it recovered 0/2 with embeddings off and 2/2 with the local BGE model. On a separate set of 8 historical paraphrases, the corresponding results were 5/8 and 6/8. Each hit must include the original text and source revision. [Method, limitations and reproduction](./benchmark/README.md#passive-source-recall)

Magi and OpenClaw each recovered 6 of 8 independently phrased historical records on the same passive corpus. In a separate blind sample of 12 LongMemEval S questions about conversations, the first five original records contained all annotated answer turns for 6 questions. [Peer comparison](./benchmark/passive_recall/README.md) · [Conversation sample and scores](./benchmark/longmemeval/results/blind-l1-s/README.md)

### Benchmark (Historical v0.1.2 Snapshot)

On **Magi v0.1.2** (2026-05-14), the memory and retrieval pipeline reached **87.2% accuracy** on LongMemEval `_s` (500 questions, LLM answer synthesis over retrieved hits, judged by `glm-5`; a second judge `bailian` scored 87.6%). The v0.1.2 answer prompt included dataset session IDs that could identify answer-bearing sessions. The effect on the score is unknown. The table records that historical run.

| LongMemEval category | Accuracy | Count |
| -------------------- | -------: | ----: |
| **Overall**          | **0.8720** | **500** |
| Multi-session        |   0.8271 |   133 |
| Single-session assistant | 0.9286 |    56 |
| Temporal reasoning   |   0.8647 |   133 |
| Knowledge update     |   0.9231 |    78 |
| Single-session preference | 0.6000 |    30 |
| Single-session user  |   0.9857 |    70 |

Raw predictions, per-question judge verdicts, caveats, and reproduction steps: [`benchmark/longmemeval/results/v0.1.2/`](./benchmark/longmemeval/results/v0.1.2/RESULTS.md). For the runner and model configuration, see [`benchmark/README.md`](./benchmark/README.md).

## Install

For a Mac that will host Magi for other devices, use the standalone **MagiServer**
bundle and follow the [service deployment guide](server/README.md). Run its
`magi-server` executable to set up or manage the service. For source development,
`./scripts/dev-server.sh` opens the same console with a separate development
configuration; `./scripts/dev-server.sh run` starts that configured deployment.

Magi is distributed as a packaged desktop application. End users do not need to install Python, Node.js, or Rust.

1. Open [GitHub Releases](https://github.com/asukaonly/magi/releases)
2. Download the latest installer for your platform:
   - **macOS 15 or later, Apple Silicon**: `Magi_<version>_aarch64.dmg`
   - **Windows**: `Magi_<version>_x64-setup.exe`
3. Install and launch Magi
4. Complete onboarding for language, model/provider setup, and basic preferences

Releases after v0.1.30 provide macOS desktop and standalone service packages only
for Apple Silicon. Intel Mac packages are no longer built or officially validated;
existing release assets are retained.

## Beta Notes

Magi is still moving quickly. Expect rough edges:

- Interfaces and data schemas may continue to change, so check release notes before upgrading
- Some plugins are still being polished, and third-party MCP compatibility is still improving
- Feedback is welcome in [Issues](https://github.com/asukaonly/magi/issues) or [Discussions](https://github.com/asukaonly/magi/discussions)

## Documentation

- [Documentation Index](./docs/README.md)
- [Project Overview](./docs/project-overview.md)
- [Product Configuration Guide](./docs/product-configuration-guide.md)
- [Task-Agent Runtime Architecture](./docs/task-agent-runtime-architecture.md)
- [Unified Plugin Architecture](./docs/plugin-extension-architecture.md)
- [Plugin Development Guide](./docs/plugin-development-guide.md)
- [Memory System Design](./docs/memory-system-design.md)

## Contributing

Issues and Pull Requests are welcome. For development environment setup, build commands, and repository structure, see [CONTRIBUTING.md](./CONTRIBUTING.md).
If you want to contribute a new external plugin, you will usually want the companion repository [magi-plugins](https://github.com/asukaonly/magi-plugins).

## About The Name

`Magi` comes from the intelligent computer system in `EVA`, and can also be read as `My Agent Gets It` - not because it always knows the answer, but because it is willing to keep getting to know you.

## License

[MIT](./LICENSE)

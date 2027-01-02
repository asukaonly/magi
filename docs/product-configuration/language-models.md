# LLM Configuration

The request owner supplies generation options. Provider capabilities and the
model's output ceiling constrain them. A thinking budget can reserve room for
a visible answer. Existing top-level temperature and max_tokens keys in
llm.yaml have no runtime effect and may be removed. Model-specific limits and
explicit request parameters remain active.

[Product Configuration Guide](../product-configuration-guide.md)

The local embedding idle timeout keeps blank input as an invalid draft instead
of silently restoring a default. It accepts at least 60 whole seconds (displayed
in minutes); both the field and Save validation explain invalid values.

The LLM configuration layer defines how Magi talks to language models.

Enabled plugin connections may contribute a model provider. The chat model
selector reads live provider metadata and saves its connection-qualified provider
ID plus an explicit model ID. The plugin connection owns its credentials; no
duplicate native provider configuration is created. The SDK does not enumerate
remote model catalogs, so model IDs are entered by the user. Unavailable plugin
providers remain visibly unavailable instead of silently switching providers.
Plugin model slots are for chat generation; embedding and image-generation
slots require their corresponding native service contracts.

Current product expectations:

- providers are explicit configured instances; a fresh config starts with no providers
- multiple provider instances can share the same provider type when they represent different accounts, gateways, or service scopes
- each provider instance stores provider-level default `api_key` and `base_url` values plus service-specific overrides under `services.chat`, `services.embedding`, `services.image_generation`, and future service blocks
- provider instances may select a backend-registry `provider_plan` when the same provider offers alternate commercial/runtime plans; a plan can override the default Base URL, default models, service model availability, provider fields, and registry pricing without becoming a separate provider type
- built-in `provider_plan` metadata currently covers Z.ai GLM CodePlan, Alibaba Cloud Model Studio Coding Plan and Token Plan, MiniMax M Plan, and Xiaomi MiMo Token Plan; each plan may expose selectable country/region endpoints such as China, Global, Singapore, and Europe, and changing the endpoint should update the provider-level Base URL while still allowing advanced manual Base URL overrides
- provider plans must declare their allowed runtime scenarios; the built-in coding/token plans are restricted to interactive chat, context decisions, and direct context compaction, and must not be used for background memory summaries, Timeline narratives, embeddings, or image generation
- Scenario fallback is resolved once by the pool. A rejected summary recipient uses the local summary fallback. Unattended calls using a chat adapter are checked again at dispatch, including nested tools and streams.
- background model work requires a normal API-backed provider instance; Settings and onboarding should prevent plan-only providers from being assigned to those scenarios and explain the boundary before save
- The Alibaba Cloud Token Plan uses its Beijing Token Plan endpoint and a dedicated subscription key. Its interactive chat presets include Qwen3.7 Plus, Qwen3.8 Flash and Qwen4 Max. The older Coding Plan recommends Qwen3.7 Plus. [Official endpoint and key configuration](https://help.aliyun.com/zh/model-studio/use-chat-client-or-development-tool/)
- provider image generation services should remain disabled by default until the user enables them
- The Anthropic SDK appends `/v1/messages` to its base URL. The official provider defaults to `https://api.anthropic.com`.
- A model vendor override belongs to the selected provider instance. Draft previews keep their own overrides. Native Messages thinking options and cache markers require the Messages transport, including when a compatible gateway advertises an Anthropic model ID.
- Model discovery and connection tests bind a masked credential to its saved instance, plan, protocol and effective service URL. Discovery follows the configured proxy and never follows redirects. Only add IDs the user selects for the target service, preserving existing manual IDs.
- Service credentials and endpoints inherit nonblank instance values. Chat, embedding, connection tests and previews resolve missing endpoints from the selected plan or standard provider registry before constructing an SDK client. An unresolvable endpoint, including a custom gateway without a URL, stops dispatch. SDK environment defaults must not redirect another provider’s credentials.
- OpenAI speech includes `gpt-realtime-2.1-mini` through Realtime WebSocket sessions with bounded PCM output, cancellation, and the configured HTTP/SOCKS proxy; existing selections of the older Speech API models remain usable until their announced shutdown on 2027-01-06
- Qwen Audio 3.1 TTS uses `/services/audio/tts/SpeechSynthesizer`, supports speed and speaking instructions, and requires a service Base URL of `https://<workspace-id>.<region>.maas.aliyuncs.com/api/v1` (`cn-beijing` or `ap-southeast-1`); existing Qwen3 TTS models retain their provider-native endpoint
- Settings can expose more fields than first-run LLM setup
- provider/model metadata should come from the backend registry rather than hardcoded frontend lists
- the November 23, 2026 catalog offers 26 recommended chat models across ten standard providers. Defaults include GPT-6.2 Sol / GPT-6 Luna, Sonnet / Haiku 5.5, GLM 5.3, Gemini 4 Hydrogen / 3.5 Flash-Lite, Grok 4.7 / 4.3, DeepSeek Flash, Qwen3.7 Plus / Qwen3.8 Flash, Kimi K3.1 Pro, MiniMax M3.1 Flash, and MiMo V2.6
- Saving settings retains unexposed scenario choices, including direct compaction and Timeline diary generation. Resolve embedding dimensions from the instance catalog including manual entries. A missing explicit model stays selected with a warning. Only an empty model gets a default.
- The preset list controls new choices. Existing selections and manually added model IDs retain their catalog metadata, output limits, and prices. Coding-plan catalogs are verified independently of their providers’ standard API catalogs
- The built-in Grok chat catalog excludes the 4.20 Multi-Agent variant. It requires xAI's multi-agent Responses workflow and does not accept Magi's client-side tools. Existing selections of that ID need a standard Grok chat model. [xAI multi-agent limitations](https://docs.x.ai/developers/model-capabilities/text/multi-agent#limitations)
- unverified or time-dependent prices remain unset with a source note; published base, regional, promotional, and long-context rates are estimates under the documented conditions, not provider invoices
- each selected model can expose a capability profile such as vision, reasoning, tool calling, and embedding support
- the editable maximum output value describes model capability (including reasoning tokens), not the token budget sent on every request; it does not force longer answers
- main chat omits output-token limits by default. Adapters supply a capacity-bounded internal default when the API requires one; no additional user configuration is exposed
- explicit output limits use the field accepted by the endpoint. GPT-5 and o-series Chat Completions, Kimi K3.1/K3.2, MiniMax M3/M4 and its hosted DeepSeek Flash, Grok 4, Qwen4 and MiMo V2.6 use `max_completion_tokens`. OpenAI Responses uses `max_output_tokens`. Anthropic Messages, direct DeepSeek, Qwen3, GLM and Gemini use `max_tokens`.
- auxiliary limits remain purpose-specific: general summaries target 4,096–32,768 tokens, persona summaries 1,024–8,192, L2 extraction 32,768, L3 prose 16,384 / structure 32,768, and strategy/interaction batch extraction 8,192; model capacity and summary destination/merge space still cap these allowances. Short classifications retain smaller limits when thinking can be disabled; required-thinking models receive a 16,384-token generation floor, bounded by context-planning headroom and model capability. These are ceilings, not requested answer lengths
- context planning reserves practical generation headroom, not the entire advertised output capacity. Output-limit termination is a distinct failure: the runtime may regenerate the current model step at a larger budget up to twice, bounded by remaining context, model capacity, cancellation and task call limits. Truncated tool arguments never execute, completed tools never replay, and exhausted recovery remains an explicit failure
- All host model calls use `ThinkingDepth`. An omitted depth uses the bridge default of medium. Explicit `NONE` requests reasoning off. The bridge rejects invalid values before dispatch and records the effective depth after resolving endpoint capabilities.
- reasoning settings are translated by model generation: adaptive-only Anthropic models receive effort controls without token budgets or sampling parameters; models that require thinking use their lowest effort when off is requested; GLM 5.3/5.4 and Kimi K3.1 use low/high/max effort. Kimi K3.2 Flash and MiniMax M3.1 Flash/M4 require thinking and accept intermediate effort. Their fixed sampling parameters are omitted. MiMo V2.6 uses its native thinking toggle and `max_completion_tokens`
- Chat keeps reasoning preferences independent of persona. The initial fast, auto and deep requests resolve to off, low and high for DeepSeek V4 Pro, and low, low and medium for GPT-6.2 Sol. The execution loop owns escalation. In DeepSeek thinking mode a host-initiated tool call carries an empty `reasoning_content` field on the wire. Existing provider values are preserved. This formatting does not add reasoning to the conversation history.
- The loop passes the original request to the adapter and records the closest host depth separately. Gemini 4 Hydrogen and Neon span low through xhigh. Carbon tops out at high. Helium spans minimal through xhigh. The host records minimal as low and xhigh as max. Grok 4.3 explicitly receives none when disabled and caps effort at medium per the reasoning parameter table. Grok 4.7 requires at least low.
- Direct DeepSeek accepts low/high/max and a thinking toggle. MiniMax-hosted DeepSeek accepts medium too. DashScope uses `enable_thinking` for DeepSeek and Qwen, and only the effort parameter for mandatory-thinking GLM 5.4. Qwen4 maps medium to high and max to xhigh. Qwen3.8 Flash maps high and max to xhigh. Only Qwen4 Max requests summarized, encrypted thinking.
- Gemini tool signatures and Qwen4 Max encrypted reasoning are replayed with the corresponding tool call, including streaming calls. An Anthropic refusal ends the step with a visible notice and discards incomplete tool calls
- MiniMax H3 Image accepts text prompts and edits images referenced by attachment ID in the current chat. The adapter records text and image token usage for pricing
- GPT-6 family calls use the native Responses API for text, images in prompts, structured output, and tool execution; requests remain stateless (`store: false`), with encrypted reasoning retained locally for tool continuation; failed, incomplete, or disconnected streams must not execute partial tool calls
- GPT-6.3 Astra requires at least low reasoning. GPT-5.4 through GPT-5.6 use Chat Completions for connection tests with reasoning explicitly disabled and Responses for reasoning with tools, including follow-up requests that replay encrypted reasoning. GPT-5.4 and GPT-5.5 translate maximum effort to `xhigh`. Sonnet and Opus 5.6 use adaptive thinking with at least low effort. Gateways serving these models need to support the corresponding endpoints.
- model metadata can include provider-published cost values; chat models use input/output token pricing, embedding models use input token pricing, and image generation models use per-image pricing when the provider bills successful generations by count
- image accounting uses either successful output/reference image counts with resolution/region rates, or separate text/image token rates. Native image adapters preserve billing counters; Gemini thought tokens are separate from its response output and are charged once at the text-output rate. Missing modality breakdowns remain unpriced rather than substituting an advertised per-image equivalent
- remote speech emits one usage record per synthesis request, including previews. Character-priced models use provider-reported billed characters (including the provider's CJK/SSML rules); legacy OpenAI character-priced speech uses the submitted character count. Token-priced speech preserves text/audio and cached modality counts, including Realtime usage. The byte-only mini speech endpoint exposes no billable token counts, so its published prices are retained but its cost remains unknown. Local synthesis has no remote API charge and is not projected into paid usage statistics
- fixed-fee coding plans should not inherit pay-as-you-go token rates unless the provider publishes plan-specific token pricing; usage accounting may retain the plan source metadata while leaving calculated cost empty
- provider account quotas and rate limits must not be represented as fixed model metadata because they vary by account, tier, region, and live provider policy
- the configurable concurrency value is a local Magi safety limit, defaults to `4`, and is isolated by provider instance, plan, endpoint host, model, and request family so separate accounts or billing modes do not block each other
- for chat endpoints on `localhost` or a loopback IP with no explicit concurrency override, and for explicit single-slot limits, Magi admits one non-interactive request at a time and keeps the queue in the host. Interactive requests go first after the current background call completes. Background work resumes 200 ms after the last foreground completion to allow follow-up model calls. Explicit limits above one and other LAN or cloud endpoints use the usual reserved-slot policy. This scheduling heuristic is independent of egress policy
- on these constrained buckets an upcoming interaction can temporarily defer background starts without acquiring a model permit. Each ticket expires after at most five seconds, may be renewed once while pending, and can be cancelled separately. A foreground admission consumes the oldest ticket on that bucket. Tickets never authorize dispatch, interrupt running work or occupy another model's capacity. Workers can ask for a short recheck delay before claiming a durable job. Continuous speculative deferral is capped at ten seconds across pre-claim checks and queued work. Running requests and real priority queues still apply. Queue diagnostics report elapsed time, priority and admission outcome without prompt or endpoint data
- foreground chat and search take priority over opening generation, post-turn analysis and chat memory extraction. Historical extraction uses the lowest priority. Ties are FIFO. After eight bypasses the oldest queued non-interactive request gets the next eligible turn
- background execution derives model priority from the task source and trigger. User work detached from a foreground turn uses medium priority. Scheduled, batch and non-interactive triggers use low priority. A nested call can lower its priority but cannot jump ahead of the enclosing work. The same rule covers streaming and non-streaming requests
- optional foreground plain-chat calls within `interactive_model_budget` share one monotonic deadline (30 seconds by default). Queueing consumes the shared time, while the per-call timeout starts at admission and is capped by the remaining time. Built-in SDK transports make one attempt per admitted call. A queue expiry is a skipped call, excluded from provider usage. The request trace records aggregate queue time, admissions, skips, timeouts and failures. Expiry leaves local work running. Built-in clients disable SDK retries for every invocation. The agent generation loop owns all scheduled generation retries, including background turns. Standalone requests have a single transport attempt
- model I/O timeouts are computed after admission and dispatch authorization. A running attempt uses the smaller of the remaining deadline and the requested I/O timeout, preserving the client default when no override is needed. This applies to plain and tool calls in both streaming modes
- a dispatch guard can reject withdrawn inputs with `ModelDispatchRejected`. The rejection propagates to the caller without logging a provider failure, storing a prompt preview or emitting a provider usage event
- the optional daily background token budget applies to scheduled agents, unattended work, batch handlers, attention watches and background memory processing. Foreground chat and explicit handoffs remain on their own shared task allowance. Only a configured zero disables this cap. Settings read failures stop the background request before dispatch. Both streaming and non-streaming requests check the usage ledger after capacity admission. A successful background call without token usage or an unavailable ledger blocks further governed calls when the cap is enabled. A missing price alone does not hide reported tokens. This check uses projected usage, so in-flight and unreported requests can exceed the threshold. It is not a hard currency limit. A deferred batch pauses for explicit resume and retains item attempts. The daily window rolls over at local midnight
- usage accounting prefers valid provider-reported cost, then a request-time snapshot of the provider instance's model price override, then published registry prices in their native currency; missing prices or unsupported billing conditions remain unknown, not zero
- chat pricing subtracts cache reads and writes from total input before charging ordinary input. Default-TTL, one-hour and twelve-hour writes are mutually exclusive buckets; reasoning tokens already included in output are never added twice. OpenAI Responses write details and Kimi request TTL must reach the usage event, including when cache diagnostics are disabled
- pricing rules select whole-request input/output tiers (not progressive slabs), effective dates, endpoint regions, explicit/implicit caching, thinking mode and service tiers. Rules override specified rates in order, then matching multipliers compose; explicit null clears a rate. Price metadata records official sources and verification dates
- peak pricing uses the request dispatch timestamp in UTC, with published Chinese holiday exclusions. DeepSeek's bundled calendar covers 2026–2027; unsupported calendar years remain unpriced until the calendar is updated. Published future prices activate on their configured dates; expired promotions without a published successor become unknown
- endpoint-specific prices must not be applied to unverified gateways. MiMo uses one host for China and overseas accounts, so overseas accounts need their official USD model-price override. GLM 4.6 and MiniMax M2.7 China prices are currently unverified; international prices must not be substituted for China prices
- Gemini's implicit cache has no separately billed storage lifetime. Explicit-cache hourly rates are reference metadata: Magi does not create or manage those remote cache resources, and must never charge their storage on every cache read
- usage statistics retain provider charges in their original currencies. The desktop report can show CNY or USD estimates across the total, trend and breakdown. Conversion uses the usage day’s Frankfurter reference rate or the latest published within the preceding week. The service stores the chosen rates locally and sends only currency and date parameters. Missing rates leave the affected estimate unavailable. The detail view lists native charges and distinguishes failed calls without usage, successful calls without usage, and usage without a matching price. Persisted request costs are snapshots and are not retroactively recalculated when the bundled price table changes. Estimates exclude account-specific credits, quotas, taxes and discounts
- usage statistics group calls by their recorded request kind. The scenario table shows localized purposes and steps, reuses the Memory settings names for memory layers, and labels unrecognized steps in the current language
- usage statistics must distinguish a successful empty result from a failed or incomplete response; failures offer retry, and changing the time window must never display a previous window as the current result
- prompt-cache diagnostics should be lightweight and privacy-safe: they may record provider cache token counters, stable hashes, sizes, selected strategy, and bounded tool names for troubleshooting, but must not persist raw prompts, tool schemas, message bodies, or tool outputs
- users can review the active model capability profile during onboarding and later in settings
- first-run LLM setup should show whether the selected provider or provider plan includes a vector model; plan-level gaps should explain that the plan is for chat only, background memory and Timeline work need a normal API provider, and memory recall remains keyword-only until an embedding model is configured
- the post-onboarding first-context prompt should surface a one-time vector-model setup reminder before recommending data-source plugins when embeddings are missing
- users add or edit provider instances from provider templates or a custom-provider template
- custom providers may define manual chat model IDs and a selectable default model
- advanced users can override capability flags, context/output limits, model cost metadata, and provider-specific JSON options for the current model; local concurrency belongs to scenario runtime settings instead of model metadata
- provider and model catalogs should be delivered by dedicated LLM catalog endpoints that already merge saved provider instances, manual chat/embedding model IDs, and metadata overrides on the backend
- Catalog responses keep pristine templates in `shadowed_templates` for IDs occupied by an instance. Editors use those templates to restore standard endpoints, service availability and model defaults. Plan model choices come from the plan catalog independently of the standard recommendations.
- provider catalog entries should expose available provider plans and resolve selected plan metadata before returning default models, default Base URL, service model lists, and pricing-bearing model metadata to the frontend
- custom-provider creation fields and defaults should be delivered by a dedicated template endpoint rather than piggybacking on generic config responses
- image generation model catalogs should expose provider-owned capability metadata such as supported sizes, supported quality values, maximum image count, and native generation protocol
- the image adapter factory owns image generation. Text model adapters do not expose a second image request path.
- image generation runtime configuration is not inferred from chat settings; it uses `services.image_generation` for timeout and native protocol, and uses service-specific API key/Base URL overrides when present before falling back to the provider-level defaults
- built-in native image generation adapters currently cover OpenAI Images, Gemini Nano Banana via stateless `interactions` (`Api-Revision: 2026-05-20`), DashScope multimodal image generation, MiniMax Image, and Z.ai Images; providers without verified native image generation should not expose image models
- image generation models must come from provider-owned registry metadata or native adapter support; manually marking a chat model as `image_output` must not create an image generation model
- generated image artifacts should be persisted into the active chat workspace and, when a chat session/turn is active, imported as managed chat attachments; provider-hosted image URLs are downloaded best-effort before falling back to the original URL
- image generation tool invocations are permission-classified as high risk because they trigger external generation and write local image artifacts

At a minimum, the product should support:

- adding, editing, enabling, disabling, and deleting provider instances
- provider-template selection
- provider-plan selection for provider templates that expose alternate plans
- provider-level API key and Base URL input
- collapsible service sections with service-specific API key and custom endpoint override input plus explicit inheritance hints
- service-local model catalog management in the provider editor, with connection testing available from the chat service section
- provider selection per scenario
- model selection
- manual chat model ID entry for custom providers
- model capability summary
- advanced capability override controls for the currently selected model
- image generation model selection constrained to models declared with native image-generation metadata

The exact provider list may evolve, but the product architecture should keep provider configuration extensible rather than hardcoding one vendor path.
The frontend may preview unsaved provider edits, but backend-owned catalog resolution remains the source of truth for how manual models, service-specific availability, and override metadata are interpreted.

The [provider settings editor](../../frontend/src/components/config-forms/LLMProviderConfigurationSection.tsx) owns the unsaved provider draft. Its [service editor](../../frontend/src/components/config-forms/ProviderServicesEditor.tsx) handles model discovery, selection and connection testing for the current draft. Closing an edited draft or changing its template requires confirmation, including when a manual model name is still being entered. Continuing keeps the draft in memory. Confirming a template change resets the editor and discards pending discovery results from the previous template.

A connection test belongs to one service, draft and selected test model. Editing
the draft, changing the test model or leaving the editor invalidates both the
displayed result and any pending response. Closing the popover or collapsing
the service keeps the selected model, pending check and result for that draft.
Only an explicit test sends a request, with one check in flight at a time.
The test popover owns outside dismissal while it is open. Keep its result
scrollable so the model picker and retry action stay reachable in small windows.

// Generated from production response schemas. Run npm run contracts:generate.
export type paths = Record<string, never>;
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /** ASRSettings */
        ASRSettings: {
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
            /**
             * Language
             * @default auto
             * @enum {string}
             */
            language: "auto" | "zh" | "en";
            /**
             * Local Model Id
             * @default sensevoice-zh-en-ja-ko-yue
             */
            local_model_id: string;
            /**
             * Mode
             * @default local
             * @enum {string}
             */
            mode: "local" | "remote";
            /**
             * Provider Id
             * @default
             */
            provider_id: string;
        };
        /** AgentConfigModel */
        AgentConfigModel: {
            /**
             * Description
             * @default Magi AI Agent Framework
             */
            description: string | null;
            /**
             * Name
             * @default magi-agent
             */
            name: string;
        };
        /** BootstrapConfigModel */
        BootstrapConfigModel: {
            /**
             * Max Rounds
             * @default 3
             */
            max_rounds: number;
            /** Opening Examples */
            opening_examples: string[];
            /**
             * Opening Line
             * @default
             */
            opening_line: string;
            /**
             * Style Instruction
             * @default
             */
            style_instruction: string;
        };
        /** ClaudeCodeSettings */
        ClaudeCodeSettings: {
            /**
             * Allowed Tools
             * @default [
             *       "Read",
             *       "Edit",
             *       "Write",
             *       "Grep",
             *       "Glob",
             *       "Bash(git diff*)",
             *       "Bash(git status*)",
             *       "Bash(pytest*)"
             *     ]
             */
            allowed_tools: string[];
            /**
             * Binary Path
             * @default
             */
            binary_path: string;
            /**
             * Default Model
             * @default
             */
            default_model: string;
            /**
             * Disallowed Tools
             * @default [
             *       "Bash(git push*)",
             *       "Bash(git commit*)",
             *       "Bash(rm*)"
             *     ]
             */
            disallowed_tools: string[];
            /**
             * Max Budget Usd
             * @default 5
             */
            max_budget_usd: number;
        };
        /** ClosenessGrowthModel */
        ClosenessGrowthModel: {
            /**
             * Close
             * @default
             */
            close: string;
            /**
             * Familiar
             * @default
             */
            familiar: string;
            /**
             * Turning Point
             * @default
             */
            turning_point: string;
        };
        /** CodeAgentProbeResponse */
        CodeAgentProbeResponse: {
            results: components["schemas"]["CodeAgentProbeResults"];
        };
        /** CodeAgentProbeResults */
        CodeAgentProbeResults: {
            claude_code: components["schemas"]["ProbeResult"];
            codex: components["schemas"]["ProbeResult"];
        };
        /** CodeAgentSettings */
        CodeAgentSettings: {
            /**
             * Auto Apply
             * @default false
             */
            auto_apply: boolean;
            claude_code: components["schemas"]["ClaudeCodeSettings"];
            codex: components["schemas"]["CodexSettings"];
            constraints: components["schemas"]["ConstraintsSettings"];
            /**
             * Default Adapter
             * @default auto
             * @enum {string}
             */
            default_adapter: "auto" | "claude_code" | "codex";
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
        };
        /** CodeAgentSettingsResponse */
        CodeAgentSettingsResponse: {
            /** Revision */
            revision: string;
            settings: components["schemas"]["CodeAgentSettings"];
            /** Workspace Used */
            workspace_used: string | null;
        };
        /** CodexSettings */
        CodexSettings: {
            /**
             * Ask For Approval
             * @default never
             * @enum {string}
             */
            ask_for_approval: "never" | "on-request" | "untrusted";
            /**
             * Binary Path
             * @default
             */
            binary_path: string;
            /**
             * Default Model
             * @default
             */
            default_model: string;
            /**
             * Sandbox
             * @default workspace-write
             * @enum {string}
             */
            sandbox: "read-only" | "workspace-write";
        };
        /**
         * CommandDescriptor
         * @description One slash command and the runtime owner of its execution.
         */
        CommandDescriptor: {
            /**
             * Argument Hint
             * @default null
             */
            argument_hint: string | null;
            /**
             * Category
             * @default
             */
            category: string;
            /**
             * Context Mode
             * @default null
             */
            context_mode: ("inline" | "fork") | null;
            /**
             * Dangerous
             * @default false
             */
            dangerous: boolean;
            /**
             * Description
             * @default
             */
            description: string;
            /**
             * Description Key
             * @default null
             */
            description_key: string | null;
            /**
             * Execution Owner
             * @enum {string}
             */
            execution_owner: "client" | "command_runner" | "agent_run" | "background_driver";
            /**
             * Kind
             * @enum {string}
             */
            kind: "client" | "control" | "tool" | "skill";
            /** Name */
            name: string;
            /**
             * Parameters
             * @default []
             */
            parameters: components["schemas"]["ToolParameter"][];
            /**
             * Reasoning Preference
             * @default null
             */
            reasoning_preference: ("auto" | "fast" | "deep") | null;
            /**
             * Tags
             * @default []
             */
            tags: string[];
            /**
             * Visibility
             * @default composer
             */
            visibility: string;
        };
        /** CommandRunResult */
        CommandRunResult: {
            /** Error */
            error: string | null;
            /** Error Code */
            error_code: string | null;
            /** Execution Time Ms */
            execution_time_ms: number;
            /** Invocation Message Id */
            invocation_message_id: string | null;
            /** Message Id */
            message_id: string;
            /** Output */
            output: string;
            /** Success */
            success: boolean;
        };
        /** ConfigResponse */
        ConfigResponse: {
            /** @default null */
            data: components["schemas"]["SystemConfigModel"] | null;
            /** Message */
            message: string;
            /** Success */
            success: boolean;
        };
        /** ConstraintsSettings */
        ConstraintsSettings: {
            /**
             * Default Timeout S
             * @default 600
             */
            default_timeout_s: number;
            /**
             * Forbid Git Commit
             * @default true
             */
            forbid_git_commit: boolean;
            /**
             * Forbid Git Push
             * @default true
             */
            forbid_git_push: boolean;
            /** Forbid Paths */
            forbid_paths: string[];
        };
        /** CrossEncoderConfigModel */
        CrossEncoderConfigModel: {
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
            /**
             * Managed Model Id
             * @default null
             */
            managed_model_id: string | null;
        };
        /** DiagnosticsConfigModel */
        DiagnosticsConfigModel: {
            /**
             * Full Content Logging Enabled
             * @default false
             */
            full_content_logging_enabled: boolean;
        };
        /**
         * DismissalKind
         * @description How the user dismissed a suggestion. Determines the TTL applied.
         * @enum {string}
         */
        DismissalKind: "transient" | "explicit" | "never";
        /** DismissalRecord */
        DismissalRecord: {
            /** Dedupe Key */
            dedupe_key: string;
            /**
             * Dismissed At
             * Format: date-time
             */
            dismissed_at: string;
            kind: components["schemas"]["DismissalKind"];
            /**
             * Title
             * @default null
             */
            title: string | null;
        };
        /** EmbeddingConfigModel */
        EmbeddingConfigModel: {
            local: components["schemas"]["EmbeddingLocalConfigModel"];
            /**
             * Mode
             * @default remote
             */
            mode: string;
        };
        /** EmbeddingLocalConfigModel */
        EmbeddingLocalConfigModel: {
            /**
             * Idle Timeout Seconds
             * @default 1800
             */
            idle_timeout_seconds: number;
            /**
             * Managed Model Id
             * @default null
             */
            managed_model_id: string | null;
            /**
             * Model Dir Path
             * @default null
             */
            model_dir_path: string | null;
            /**
             * Model Source
             * @default managed
             */
            model_source: string;
            /**
             * Variant
             * @default null
             */
            variant: string | null;
        };
        /**
         * EndpointRef
         * @description Address one contribution target without conflating it with a user/session.
         */
        EndpointRef: {
            /** Connection Id */
            connection_id: string | null;
            /** Contribution Id */
            contribution_id: string;
            /**
             * Device Id
             * @default null
             */
            device_id: string | null;
            /** Target Id */
            target_id: string;
            /**
             * Thread Id
             * @default null
             */
            thread_id: string | null;
        };
        /** EntitySemanticEdgeConfigModel */
        EntitySemanticEdgeConfigModel: {
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
        };
        /** GraphSpreadingConfigModel */
        GraphSpreadingConfigModel: {
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
        };
        /**
         * HistoryPerformanceSettings
         * @description Resource preferences for rebuildable history features, independent of retention.
         */
        HistoryPerformanceSettings: {
            /**
             * Cache Mib
             * @default null
             */
            cache_mib: number | null;
            /**
             * Mode
             * @default auto
             * @enum {string}
             */
            mode: "economy" | "auto" | "speed";
            /**
             * Prewarm
             * @default null
             */
            prewarm: boolean | null;
        };
        /** HookDescription */
        HookDescription: {
            event_type: components["schemas"]["HookEventType"];
            /** Matcher */
            matcher: string | null;
            /** Source */
            source: string | null;
        };
        /**
         * HookEventType
         * @description Events that the model / runtime can fire into the gateway.
         * @enum {string}
         */
        HookEventType: "PreToolUse" | "PostToolUse" | "PreSkillUse" | "PostSkillUse" | "UserPromptSubmit";
        /** HooksListResponse */
        HooksListResponse: {
            /** Entries */
            entries: components["schemas"]["HookDescription"][];
            /** Total */
            readonly total: number;
        };
        /** IdentityCoreModel */
        IdentityCoreModel: {
            /** Attention Biases */
            attention_biases: string[];
            /**
             * Identity Statement
             * @default
             */
            identity_statement: string;
            /**
             * Prompt Mode
             * @constant
             */
            prompt_mode?: "freeform";
            /** Values Loved */
            values_loved: string[];
            /** Values Rejected */
            values_rejected: string[];
        };
        /** IdiolectModel */
        IdiolectModel: {
            /**
             * Chattiness
             * @default 0.5
             */
            chattiness: number;
            /**
             * Sentence Style
             * @default
             */
            sentence_style: string;
            /** Structural Quirks */
            structural_quirks: string[];
            /** Vocab Available */
            vocab_available: string[];
            /** Vocab Avoided */
            vocab_avoided: string[];
        };
        /**
         * LLMCapabilitiesSettings
         * @description Declared capability flags for the active LLM.
         */
        LLMCapabilitiesSettings: {
            /**
             * Embedding
             * @default false
             */
            embedding: boolean;
            /**
             * Image Output
             * @default false
             */
            image_output: boolean;
            /**
             * Reasoning
             * @default true
             */
            reasoning: boolean;
            /**
             * Tool Calling
             * @default true
             */
            tool_calling: boolean;
            /**
             * Vision
             * @default false
             */
            vision: boolean;
        };
        /**
         * LLMCapabilityOverridesSettings
         * @description Per-model capability overrides applied on top of registry metadata.
         */
        LLMCapabilityOverridesSettings: {
            /**
             * Embedding
             * @default null
             */
            embedding: boolean | null;
            /**
             * Image Output
             * @default null
             */
            image_output: boolean | null;
            /**
             * Reasoning
             * @default null
             */
            reasoning: boolean | null;
            /**
             * Tool Calling
             * @default null
             */
            tool_calling: boolean | null;
            /**
             * Vision
             * @default null
             */
            vision: boolean | null;
        };
        /**
         * LLMConcurrencyOverrideSettings
         * @description Shared concurrency override for a concrete provider-model family.
         */
        LLMConcurrencyOverrideSettings: {
            /**
             * Max Concurrency
             * @default null
             */
            max_concurrency: number | null;
        };
        /** LLMConfigModel */
        LLMConfigModel: {
            /**
             * @description Read-only effort choices for the active core connection.
             * @default null
             */
            core_reasoning: components["schemas"]["ReasoningOptions"] | null;
            /** Model Runtime Overrides */
            model_runtime_overrides: {
                [key: string]: components["schemas"]["LLMConcurrencyOverrideSettings"];
            };
            /** Providers */
            providers: {
                [key: string]: components["schemas"]["LLMProviderConfigModel"];
            };
            /** Selections */
            selections: {
                [key: string]: components["schemas"]["LLMSelectionConfigModel"];
            };
        };
        /**
         * LLMLimitsOverrideSettings
         * @description Per-model numeric limit overrides applied on top of registry metadata.
         */
        LLMLimitsOverrideSettings: {
            /**
             * Context Window
             * @default null
             */
            context_window: number | null;
            /**
             * Max Output Tokens
             * @default null
             */
            max_output_tokens: number | null;
            /**
             * Max Schema Tokens
             * @default null
             */
            max_schema_tokens: number | null;
            /**
             * Max Tool Schemas
             * @default null
             */
            max_tool_schemas: number | null;
        };
        /**
         * LLMModelCostModel
         * @description Provider-published prices; absent rates mean unknown, never free.
         */
        LLMModelCostModel: {
            /**
             * Audio Input Per Million Tokens
             * @default null
             */
            audio_input_per_million_tokens: number | null;
            /**
             * Audio Output Per Million Tokens
             * @default null
             */
            audio_output_per_million_tokens: number | null;
            /**
             * Cache Storage Per Million Token Hours
             * @default null
             */
            cache_storage_per_million_token_hours: number | null;
            /**
             * Cache Write 12H Per Million Tokens
             * @default null
             */
            cache_write_12h_per_million_tokens: number | null;
            /**
             * Cache Write 1H Per Million Tokens
             * @default null
             */
            cache_write_1h_per_million_tokens: number | null;
            /**
             * Cache Write Per Million Tokens
             * @default null
             */
            cache_write_per_million_tokens: number | null;
            /**
             * Cached Audio Input Per Million Tokens
             * @default null
             */
            cached_audio_input_per_million_tokens: number | null;
            /**
             * Cached Image Input Per Million Tokens
             * @default null
             */
            cached_image_input_per_million_tokens: number | null;
            /**
             * Cached Input Per Million Tokens
             * @default null
             */
            cached_input_per_million_tokens: number | null;
            /**
             * Currency
             * @default USD
             */
            currency: string;
            /** Endpoint Hosts */
            endpoint_hosts: string[];
            /**
             * Image Input Per Million Tokens
             * @default null
             */
            image_input_per_million_tokens: number | null;
            /**
             * Image Output Per Million Tokens
             * @default null
             */
            image_output_per_million_tokens: number | null;
            /**
             * Input Per Million Tokens
             * @default null
             */
            input_per_million_tokens: number | null;
            /**
             * Output Per Million Tokens
             * @default null
             */
            output_per_million_tokens: number | null;
            /** @default null */
            peak_pricing: components["schemas"]["LLMPeakPricing"] | null;
            /**
             * Per Image
             * @default null
             */
            per_image: number | null;
            /**
             * Per Input Image
             * @default null
             */
            per_input_image: number | null;
            /**
             * Per Million Characters
             * @default null
             */
            per_million_characters: number | null;
            /** Rules */
            rules: components["schemas"]["LLMPricingRule"][];
            /**
             * Source
             * @default null
             */
            source: string | null;
            /**
             * Source Note
             * @default null
             */
            source_note: string | null;
            /**
             * Verified On
             * @default null
             */
            verified_on: string | null;
        };
        /**
         * LLMModelMetadataOverrideSettings
         * @description User-defined metadata override for any provider model.
         */
        LLMModelMetadataOverrideSettings: {
            capabilities: components["schemas"]["LLMCapabilityOverridesSettings"];
            /** @default null */
            cost: components["schemas"]["LLMModelCostModel"] | null;
            /**
             * Description
             * @default null
             */
            description: string | null;
            /**
             * Dimensions
             * @default null
             */
            dimensions: number[] | null;
            /**
             * Hidden
             * @default null
             */
            hidden: boolean | null;
            /**
             * Icon
             * @default null
             */
            icon: string | null;
            /**
             * Input Modalities
             * @default null
             */
            input_modalities: string[] | null;
            /**
             * Label
             * @default null
             */
            label: string | null;
            limits: components["schemas"]["LLMLimitsOverrideSettings"];
            /**
             * Output Modalities
             * @default null
             */
            output_modalities: string[] | null;
            /**
             * Preferred
             * @default null
             */
            preferred: boolean | null;
            /**
             * Provider Options Example
             * @default null
             */
            provider_options_example: {
                [key: string]: unknown;
            } | null;
            /**
             * Source Note
             * @default null
             */
            source_note: string | null;
            /**
             * @description Behavioral vendor override. Set this on custom-gateway models (OneAPI etc.) so the runtime picks the correct reasoning / tool-calling payload shape rather than guessing from URL.
             * @default null
             */
            vendor: components["schemas"]["ModelVendor"] | null;
        };
        /**
         * LLMPeakPricing
         * @description UTC weekday peak windows, excluding published Chinese holiday dates.
         */
        LLMPeakPricing: {
            /** Calendar Years */
            calendar_years: number[];
            /** Holidays */
            holidays: [
                string,
                string
            ][];
            /** Multiplier */
            multiplier: number;
            /** Sources */
            sources: string[];
            /** Utc Windows */
            utc_windows: [
                number,
                number
            ][];
        };
        /**
         * LLMPricingRule
         * @description Matching rules override rates in order; multipliers compose afterward.
         */
        LLMPricingRule: {
            /**
             * Cache Mode
             * @default null
             */
            cache_mode: ("implicit" | "explicit") | null;
            /** Endpoint Hosts */
            endpoint_hosts: string[];
            /**
             * Ends At
             * @default null
             */
            ends_at: string | null;
            /** Image Sizes */
            image_sizes: string[];
            /**
             * Inference Geo
             * @default null
             */
            inference_geo: string | null;
            /**
             * Max Input Tokens
             * @default null
             */
            max_input_tokens: number | null;
            /**
             * Max Output Tokens
             * @default null
             */
            max_output_tokens: number | null;
            /**
             * Min Input Tokens
             * @default null
             */
            min_input_tokens: number | null;
            /**
             * Min Output Tokens
             * @default null
             */
            min_output_tokens: number | null;
            /**
             * Multiplier
             * @default 1
             */
            multiplier: number;
            rates: components["schemas"]["LLMRateOverrides"];
            /** Service Tiers */
            service_tiers: string[];
            /**
             * Starts At
             * @default null
             */
            starts_at: string | null;
            /**
             * Thinking
             * @default null
             */
            thinking: boolean | null;
        };
        /**
         * LLMProviderASRSettings
         * @description OpenAI file-transcription protocol configuration.
         */
        LLMProviderASRSettings: {
            /**
             * Api Key
             * @default null
             */
            api_key: string | null;
            /**
             * Base Url
             * @default null
             */
            base_url: string | null;
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
            /**
             * Model
             * @default null
             */
            model: string | null;
            /**
             * Timeout
             * @default 90
             */
            timeout: number;
        };
        /** LLMProviderConfigModel */
        LLMProviderConfigModel: {
            /**
             * Api Format
             * @default null
             */
            api_format: string | null;
            /**
             * Api Key
             * @default null
             */
            api_key: string | null;
            /**
             * Base Url
             * @default null
             */
            base_url: string | null;
            /**
             * Custom Default Model
             * @default null
             */
            custom_default_model: string | null;
            /** Custom Models */
            custom_models: string[];
            /**
             * Display Name
             * @default OpenAI
             */
            display_name: string;
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /** Model Metadata Overrides */
            model_metadata_overrides: {
                [key: string]: components["schemas"]["LLMModelMetadataOverrideSettings"];
            };
            /**
             * Provider Plan
             * @default null
             */
            provider_plan: string | null;
            /**
             * Provider Type
             * @default openai
             */
            provider_type: string;
            services: components["schemas"]["LLMProviderServicesConfigModel"];
        };
        /** LLMProviderConnectionConfigModel */
        LLMProviderConnectionConfigModel: {
            /**
             * Api Key
             * @default null
             */
            api_key: string | null;
            /**
             * Base Url
             * @default null
             */
            base_url: string | null;
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
        };
        /** LLMProviderImageGenerationConfigModel */
        LLMProviderImageGenerationConfigModel: {
            /**
             * Api Key
             * @default null
             */
            api_key: string | null;
            /**
             * Base Url
             * @default null
             */
            base_url: string | null;
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
            /**
             * Native Protocol
             * @default null
             */
            native_protocol: string | null;
            /**
             * Timeout
             * @default 180
             */
            timeout: number;
        };
        /** LLMProviderServicesConfigModel */
        LLMProviderServicesConfigModel: {
            asr: components["schemas"]["LLMProviderASRSettings"];
            chat: components["schemas"]["LLMProviderConnectionConfigModel"];
            embedding: components["schemas"]["LLMProviderConnectionConfigModel"];
            image_generation: components["schemas"]["LLMProviderImageGenerationConfigModel"];
            tts: components["schemas"]["LLMProviderTTSSettings"];
        };
        /**
         * LLMProviderTTSSettings
         * @description Provider-specific speech generation service settings.
         */
        LLMProviderTTSSettings: {
            /**
             * Api Key
             * @default null
             */
            api_key: string | null;
            /**
             * Base Url
             * @default null
             */
            base_url: string | null;
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
            /**
             * Protocol
             * @default openai
             * @enum {string}
             */
            protocol: "openai" | "openai_compatible" | "minimax" | "dashscope";
            /**
             * Timeout
             * @default 90
             */
            timeout: number;
        };
        /**
         * LLMRateOverrides
         * @description Omitted prices inherit; explicit null makes the price unknown.
         */
        LLMRateOverrides: {
            /** Audio Input Per Million Tokens */
            audio_input_per_million_tokens?: number | null;
            /** Audio Output Per Million Tokens */
            audio_output_per_million_tokens?: number | null;
            /** Cache Storage Per Million Token Hours */
            cache_storage_per_million_token_hours?: number | null;
            /** Cache Write 12H Per Million Tokens */
            cache_write_12h_per_million_tokens?: number | null;
            /** Cache Write 1H Per Million Tokens */
            cache_write_1h_per_million_tokens?: number | null;
            /** Cache Write Per Million Tokens */
            cache_write_per_million_tokens?: number | null;
            /** Cached Audio Input Per Million Tokens */
            cached_audio_input_per_million_tokens?: number | null;
            /** Cached Image Input Per Million Tokens */
            cached_image_input_per_million_tokens?: number | null;
            /** Cached Input Per Million Tokens */
            cached_input_per_million_tokens?: number | null;
            /** Currency */
            currency?: string | null;
            /** Image Input Per Million Tokens */
            image_input_per_million_tokens?: number | null;
            /** Image Output Per Million Tokens */
            image_output_per_million_tokens?: number | null;
            /** Input Per Million Tokens */
            input_per_million_tokens?: number | null;
            /** Output Per Million Tokens */
            output_per_million_tokens?: number | null;
            /** Per Image */
            per_image?: number | null;
            /** Per Input Image */
            per_input_image?: number | null;
            /** Per Million Characters */
            per_million_characters?: number | null;
        };
        /** LLMSelectionConfigModel */
        LLMSelectionConfigModel: {
            capabilities: components["schemas"]["LLMCapabilitiesSettings"];
            /**
             * Capability Override Enabled
             * @default false
             */
            capability_override_enabled: boolean;
            /**
             * Embedding Dimension
             * @default null
             */
            embedding_dimension: number | null;
            limits: components["schemas"]["LLMSelectionLimitsSettings"];
            /**
             * Model
             * @default
             */
            model: string;
            /**
             * Provider Id
             * @default
             */
            provider_id: string;
            /** Provider Options */
            provider_options: {
                [key: string]: unknown;
            };
        };
        /**
         * LLMSelectionLimitsSettings
         * @description Per-scenario numeric limits that remain local to scenario selection.
         */
        LLMSelectionLimitsSettings: {
            /**
             * Context Window
             * @default null
             */
            context_window: number | null;
            /**
             * Max Output Tokens
             * @default null
             */
            max_output_tokens: number | null;
            /**
             * Max Schema Tokens
             * @default null
             */
            max_schema_tokens: number | null;
            /**
             * Max Tool Schemas
             * @default null
             */
            max_tool_schemas: number | null;
        };
        /** ListCommandsResponse */
        ListCommandsResponse: {
            /** Data */
            data: components["schemas"]["CommandDescriptor"][];
        };
        /** MemoryConfigModel */
        MemoryConfigModel: {
            /** Archive Path */
            archive_path: string | null;
            /**
             * Background Llm Daily Token Budget
             * @default 0
             */
            background_llm_daily_token_budget: number;
            /** Db Path */
            db_path: string | null;
            embedding: components["schemas"]["EmbeddingConfigModel"];
            entity_semantic_edges: components["schemas"]["EntitySemanticEdgeConfigModel"];
            /**
             * External Memory Use
             * @default query_only
             * @enum {string}
             */
            external_memory_use: "query_only" | "chat_association";
            graph_spreading: components["schemas"]["GraphSpreadingConfigModel"];
            /**
             * History Behavior
             * @default archive
             */
            history_behavior: string;
            history_performance: components["schemas"]["HistoryPerformanceSettings"];
            l0: components["schemas"]["MemoryL0ConfigModel"];
            l1: components["schemas"]["MemoryL1ConfigModel"];
            l2: components["schemas"]["MemoryL2ConfigModel"];
            l3: components["schemas"]["MemoryL3ConfigModel"];
            l4: components["schemas"]["MemoryL4ConfigModel"];
            /** Owner Channel Refs */
            owner_channel_refs: string[];
            privacy_filter: components["schemas"]["PrivacyFilterConfigModel"];
            query_expansion: components["schemas"]["QueryExpansionConfigModel"];
            reranker: components["schemas"]["MemoryRerankerConfigModel"];
            /**
             * Retention Days
             * @default 90
             */
            retention_days: number;
        };
        /** MemoryL0ConfigModel */
        MemoryL0ConfigModel: {
            /**
             * Attention Update Idle Seconds
             * @default 30
             */
            attention_update_idle_seconds: number;
            /**
             * Attention Update Max Delay Seconds
             * @default 90
             */
            attention_update_max_delay_seconds: number;
            /**
             * Attention Update Turn Threshold
             * @default 3
             */
            attention_update_turn_threshold: number;
            /**
             * Checkpoint Interval Seconds
             * @default 30
             */
            checkpoint_interval_seconds: number;
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
        };
        /** MemoryL1ConfigModel */
        MemoryL1ConfigModel: {
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Retention Days
             * @default 90
             */
            retention_days: number;
            /**
             * Vectors Enabled
             * @default true
             */
            vectors_enabled: boolean;
        };
        /** MemoryL2ConfigModel */
        MemoryL2ConfigModel: {
            /**
             * Auto Extract Relations
             * @default true
             */
            auto_extract_relations: boolean;
            /**
             * Batch Flush Interval Seconds
             * @default 60
             */
            batch_flush_interval_seconds: number;
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Portrait Projection Refresh Delay Seconds
             * @default 120
             */
            portrait_projection_refresh_delay_seconds: number;
            /**
             * Shadow Conflict Notification Enabled
             * @default true
             */
            shadow_conflict_notification_enabled: boolean;
            /**
             * Vectors Enabled
             * @default true
             */
            vectors_enabled: boolean;
        };
        /** MemoryL3ConfigModel */
        MemoryL3ConfigModel: {
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Hour Llm Summary Enabled
             * @default false
             */
            hour_llm_summary_enabled: boolean;
            /**
             * Llm Summary Enabled
             * @default true
             */
            llm_summary_enabled: boolean;
            /**
             * Retention Days
             * @default 365
             */
            retention_days: number;
            /**
             * Temporal Llm Min Event Count
             * @default 2
             */
            temporal_llm_min_event_count: number;
            /**
             * Temporal Llm Timeout Seconds
             * @default null
             */
            temporal_llm_timeout_seconds: number | null;
            /**
             * Vectors Enabled
             * @default true
             */
            vectors_enabled: boolean;
        };
        /** MemoryL4ConfigModel */
        MemoryL4ConfigModel: {
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Inactive Skill Min Attempts
             * @default 5
             */
            inactive_skill_min_attempts: number;
            /**
             * Inactive Skill Retention Days
             * @default 30
             */
            inactive_skill_retention_days: number;
            /**
             * Vectors Enabled
             * @default true
             */
            vectors_enabled: boolean;
        };
        /** MemoryRerankerConfigModel */
        MemoryRerankerConfigModel: {
            cross_encoder: components["schemas"]["CrossEncoderConfigModel"];
            /**
             * Top K
             * @default 8
             */
            top_k: number;
        };
        /**
         * ModelVendor
         * @description The behavioral vendor a model belongs to.
         *
         *     ``provider`` is *who hosts the endpoint* (which can be an OneAPI-style
         *     gateway). ``vendor`` is *who built the model* and therefore decides
         *     payload shape: how reasoning is expressed, how tool-calling is
         *     serialized, where system prompts live, etc.
         *
         *     A single OneAPI gateway may proxy ``glm-4-plus`` (vendor=GLM),
         *     ``qwen-max`` (vendor=DASHSCOPE), and ``claude-sonnet-4-6``
         *     (vendor=ANTHROPIC) under the same ``provider``. Routing dialects off
         *     provider name would misroute each of these; routing off vendor is
         *     correct.
         *
         *     ``GENERIC`` means "OpenAI-compatible transport, no vendor-specific
         *     extensions"; reasoning / thinking knobs are not injected.
         * @enum {string}
         */
        ModelVendor: "openai" | "deepseek" | "anthropic" | "glm" | "dashscope" | "grok" | "gemini" | "kimi" | "minimax" | "xiaomimimo" | "generic";
        /** NetworkProxyConfigModel */
        NetworkProxyConfigModel: {
            /**
             * Enabled
             * @default false
             */
            enabled: boolean;
            /**
             * Host
             * @default 127.0.0.1
             */
            host: string;
            /**
             * Password
             * @default
             */
            password: string;
            /**
             * Port
             * @default 7890
             */
            port: number;
            /**
             * Proxy Type
             * @default http
             */
            proxy_type: string;
            /**
             * Username
             * @default
             */
            username: string;
        };
        /** OnboardingStatusDataModel */
        OnboardingStatusDataModel: {
            /** Completed */
            completed: boolean;
        };
        /** OnboardingStatusResponse */
        OnboardingStatusResponse: {
            data: components["schemas"]["OnboardingStatusDataModel"];
            /** Message */
            message: string;
            /** Success */
            success: boolean;
        };
        /** OnboardingTemplateDataModel */
        OnboardingTemplateDataModel: {
            config: components["schemas"]["SystemConfigModel"];
        };
        /** OnboardingTemplateResponse */
        OnboardingTemplateResponse: {
            /** @default null */
            data: components["schemas"]["OnboardingTemplateDataModel"] | null;
            /** Message */
            message: string;
            /** Success */
            success: boolean;
        };
        /**
         * ParameterType
         * @description Tool parameter type enum.
         * @enum {string}
         */
        ParameterType: "string" | "integer" | "float" | "boolean" | "array" | "object" | "file";
        /** PersonalityConfigModel */
        PersonalityConfigModel: {
            /**
             * Appearance Prompt
             * @default
             */
            appearance_prompt: string;
            /**
             * Avatar
             * @default
             */
            avatar: string;
            /** @default null */
            bootstrap: components["schemas"]["BootstrapConfigModel"] | null;
            closeness_growth: components["schemas"]["ClosenessGrowthModel"];
            /**
             * Description
             * @default
             */
            description: string;
            identity_core: components["schemas"]["IdentityCoreModel"];
            idiolect: components["schemas"]["IdiolectModel"];
            /** Interim Lines */
            interim_lines: {
                [key: string]: string[];
            };
            /**
             * Name
             * @default AI Assistant
             */
            name: string;
            /** Registers */
            registers: {
                [key: string]: components["schemas"]["RegisterModel"];
            };
            /** Situational Shifts */
            situational_shifts: components["schemas"]["SituationalShiftModel"][];
        };
        /** PersonalitySettingsModel */
        PersonalitySettingsModel: {
            /**
             * Background Reflection Enabled
             * @default false
             */
            background_reflection_enabled: boolean;
            /**
             * Proactive Sharing Enabled
             * @default false
             */
            proactive_sharing_enabled: boolean;
            /**
             * Reflection Daily Limit
             * @default 2
             */
            reflection_daily_limit: number;
            /**
             * State Memory Enabled
             * @default true
             */
            state_memory_enabled: boolean;
            /**
             * State Transition Enabled
             * @default true
             */
            state_transition_enabled: boolean;
        };
        /** PrivacyFilterConfigModel */
        PrivacyFilterConfigModel: {
            /** Blocked Domain Patterns */
            blocked_domain_patterns: string[];
            /** Blocked Path Patterns */
            blocked_path_patterns: string[];
            /**
             * Default Action
             * @default local_only
             * @enum {string}
             */
            default_action: "local_only" | "drop";
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Redact Cloud Egress
             * @default true
             */
            redact_cloud_egress: boolean;
        };
        /** PrivacyFilterTestDataModel */
        PrivacyFilterTestDataModel: {
            /**
             * Action
             * @enum {string}
             */
            action: "allow" | "local_only" | "drop";
            /**
             * Chat Llm Is Local
             * @default false
             */
            chat_llm_is_local: boolean;
            /**
             * Cloud Egress Outcome
             * @default sent_unchanged
             * @enum {string}
             */
            cloud_egress_outcome: "not_ingested" | "blocked_local_only" | "local_chat_model" | "sent_redacted" | "sent_unchanged";
            /**
             * Evaluated Rules
             * @default saved
             * @enum {string}
             */
            evaluated_rules: "draft" | "saved";
            /**
             * Matched Rule
             * @default null
             */
            matched_rule: string | null;
            /**
             * Reason
             * @default null
             */
            reason: string | null;
            recipients: components["schemas"]["PrivacyRecipientSettings"];
            /**
             * Redacted Text
             * @default
             */
            redacted_text: string;
            /**
             * Was Redacted
             * @default false
             */
            was_redacted: boolean;
        };
        /** PrivacyFilterTestResponse */
        PrivacyFilterTestResponse: {
            data: components["schemas"]["PrivacyFilterTestDataModel"];
            /** Message */
            message: string;
            /** Success */
            success: boolean;
        };
        /** PrivacyRecipientSettings */
        PrivacyRecipientSettings: {
            /**
             * Auxiliary
             * @enum {string}
             */
            auxiliary: "service" | "local_endpoint" | "remote_or_unknown" | "off";
            /**
             * Core
             * @enum {string}
             */
            core: "service" | "local_endpoint" | "remote_or_unknown" | "off";
            /**
             * Embedding
             * @enum {string}
             */
            embedding: "service" | "local_endpoint" | "remote_or_unknown" | "off";
            /**
             * Memory Summarizer
             * @enum {string}
             */
            memory_summarizer: "service" | "local_endpoint" | "remote_or_unknown" | "off";
            /**
             * Vector Storage
             * @enum {string}
             */
            vector_storage: "service" | "local_endpoint" | "remote_or_unknown" | "off";
        };
        /** ProbeResult */
        ProbeResult: {
            /** Binary Path */
            binary_path: string | null;
            /** Detected At */
            detected_at: number;
            /** Error */
            error: string | null;
            /** Extras */
            extras: {
                [key: string]: unknown;
            };
            /** Installed */
            installed: boolean;
            /**
             * Name
             * @enum {string}
             */
            name: "claude_code" | "codex";
            /** Version */
            version: string | null;
        };
        /** QueryExpansionConfigModel */
        QueryExpansionConfigModel: {
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Max Expansions
             * @default 2
             */
            max_expansions: number;
        };
        /**
         * ReasoningEffort
         * @description Exact choices exposed by the selected transport, including toggle-only models.
         * @enum {string}
         */
        ReasoningEffort: "off" | "on" | "minimal" | "low" | "medium" | "high" | "xhigh" | "max";
        /**
         * ReasoningOptions
         * @description Only choices that can be expressed exactly on the current connection.
         */
        ReasoningOptions: {
            /** Efforts */
            efforts: components["schemas"]["ReasoningEffort"][];
            /** Model Key */
            model_key: string;
        };
        /** RegisterModel */
        RegisterModel: {
            /**
             * Behavior
             * @default
             */
            behavior: string;
            /**
             * Description
             * @default
             */
            description: string;
            /** Examples */
            examples: string[];
        };
        /** RunSkillAsBackgroundResponse */
        RunSkillAsBackgroundResponse: {
            /** Invocation Text */
            invocation_text: string;
            /** Pending Message Id */
            pending_message_id: string;
            /** Selected Tools */
            selected_tools: string[];
            /** Task Id */
            task_id: string;
            /** Title */
            title: string;
        };
        /** SecretStorageStatusModel */
        SecretStorageStatusModel: {
            /** Backend */
            backend: string;
            /** Detail */
            detail: string;
            /** Secure */
            secure: boolean;
        };
        /** SecurityStatusDataModel */
        SecurityStatusDataModel: {
            /** Blocked Domain Count */
            blocked_domain_count: number;
            /** Blocked Path Count */
            blocked_path_count: number;
            /**
             * Default Action
             * @enum {string}
             */
            default_action: "local_only" | "drop";
            /** Default Blocked Domain Patterns */
            default_blocked_domain_patterns: string[];
            /** Default Blocked Path Patterns */
            default_blocked_path_patterns: string[];
            /** Privacy Filter Enabled */
            privacy_filter_enabled: boolean;
            /** Redact Cloud Egress */
            redact_cloud_egress: boolean;
            secret_storage: components["schemas"]["SecretStorageStatusModel"];
        };
        /** SecurityStatusResponse */
        SecurityStatusResponse: {
            data: components["schemas"]["SecurityStatusDataModel"];
            /** Message */
            message: string;
            /** Success */
            success: boolean;
        };
        /** SituationalShiftModel */
        SituationalShiftModel: {
            /**
             * Serious Clamp
             * @default false
             */
            serious_clamp: boolean;
            /**
             * Shift
             * @default
             */
            shift: string;
            /**
             * When
             * @default
             */
            when: string;
        };
        /** SpeechSettings */
        SpeechSettings: {
            asr: components["schemas"]["ASRSettings"];
            tts: components["schemas"]["TTSSettings"];
        };
        /** SystemConfigModel */
        SystemConfigModel: {
            agent: components["schemas"]["AgentConfigModel"];
            diagnostics: components["schemas"]["DiagnosticsConfigModel"];
            llm: components["schemas"]["LLMConfigModel"];
            memory: components["schemas"]["MemoryConfigModel"];
            network: components["schemas"]["NetworkProxyConfigModel"];
            personality: components["schemas"]["PersonalityConfigModel"];
            personalitySettings: components["schemas"]["PersonalitySettingsModel"];
            preferences: components["schemas"]["UserPreferencesModel"];
            /**
             * Revision
             * @description Snapshot revision required for general configuration writes.
             * @default null
             */
            revision: string | null;
            /** Skills */
            skills: string[];
            speech: components["schemas"]["SpeechSettings"];
            timeline: components["schemas"]["TimelineConfigModel"];
        };
        /** TTSSettings */
        TTSSettings: {
            /**
             * Emotion
             * @default
             */
            emotion: string;
            /**
             * Engine
             * @default local
             * @enum {string}
             */
            engine: "local" | "remote";
            /**
             * Instructions
             * @default
             */
            instructions: string;
            /**
             * Local Codec Path
             * @default
             */
            local_codec_path: string;
            /**
             * Local Model
             * @default voxcpm2-8bit
             * @enum {string}
             */
            local_model: "voxcpm2-8bit" | "moss-tts-nano" | "qwen3-tts-customvoice-8bit" | "moss-tts-local-1.5-4bit" | "kokoro-multi-lang-v1_0" | "vits-melo-tts-zh_en";
            /**
             * Local Model Path
             * @default
             */
            local_model_path: string;
            /**
             * Local Speed
             * @default 1
             */
            local_speed: number;
            /**
             * Local Voice
             * @default
             */
            local_voice: string;
            /**
             * Provider Id
             * @default null
             */
            provider_id: string | null;
            /**
             * Reference Audio
             * @default
             */
            reference_audio: string;
            /**
             * Remote Model
             * @default
             */
            remote_model: string;
            /**
             * Remote Speed
             * @default 1
             */
            remote_speed: number;
            /**
             * Remote Voice
             * @default
             */
            remote_voice: string;
            /**
             * Voice Description
             * @default
             */
            voice_description: string;
            /** Voice Presets */
            voice_presets: components["schemas"]["TTSVoicePreset"][];
            /**
             * Voice Seed
             * @default 42
             */
            voice_seed: number;
        };
        /**
         * TTSVoicePreset
         * @description A named, model-specific voice recipe; never a portable speaker identity.
         */
        TTSVoicePreset: {
            /**
             * Description
             * @default
             */
            description: string;
            /** Id */
            id: string;
            /**
             * Model Id
             * @enum {string}
             */
            model_id: "voxcpm2-8bit" | "moss-tts-nano" | "qwen3-tts-customvoice-8bit" | "moss-tts-local-1.5-4bit" | "kokoro-multi-lang-v1_0" | "vits-melo-tts-zh_en";
            /** Name */
            name: string;
            /**
             * Reference Audio
             * @default
             */
            reference_audio: string;
            /**
             * Seed
             * @default 42
             */
            seed: number;
            /**
             * Speed
             * @default 1
             */
            speed: number;
            /**
             * Voice
             * @default
             */
            voice: string;
        };
        /** TimelineConfigModel */
        TimelineConfigModel: {
            sources: components["schemas"]["TimelineSourcesConfigModel"];
        };
        /** TimelineSourceConfigModel */
        TimelineSourceConfigModel: {
            /**
             * Default Retention Mode
             * @default analyze_only
             */
            default_retention_mode: string;
            /** Edge Whitelist */
            edge_whitelist: string[];
            /**
             * Enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Fetch Page Content
             * @default false
             */
            fetch_page_content: boolean;
            /**
             * Source Path
             * @default null
             */
            source_path: string | null;
            /**
             * Storage Mode
             * @default managed
             */
            storage_mode: string;
            /**
             * Sync Interval Minutes
             * @default 15
             */
            sync_interval_minutes: number;
            /**
             * Sync Mode
             * @default interval
             */
            sync_mode: string;
        };
        /** TimelineSourcesConfigModel */
        TimelineSourcesConfigModel: {
            /** @default null */
            calendar: components["schemas"]["TimelineSourceConfigModel"] | null;
            /** @default null */
            chrome_history: components["schemas"]["TimelineSourceConfigModel"] | null;
            /** @default null */
            git_activity: components["schemas"]["TimelineSourceConfigModel"] | null;
            /** @default null */
            netease_music: components["schemas"]["TimelineSourceConfigModel"] | null;
            photo_library: components["schemas"]["TimelineSourceConfigModel"];
            /** @default null */
            screen_time: components["schemas"]["TimelineSourceConfigModel"] | null;
            /** @default null */
            terminal_history: components["schemas"]["TimelineSourceConfigModel"] | null;
        };
        /**
         * ToolConfigResponse
         * @description Tool configuration response
         */
        ToolConfigResponse: {
            /**
             * Category
             * @description Tool category
             */
            category: string;
            /**
             * Config Specs
             * @description Config specifications
             */
            config_specs: components["schemas"]["ToolConfigSpecResponse"][];
            /**
             * Configurable
             * @description Whether the center persists independent settings for this tool
             */
            configurable: boolean;
            /**
             * Current Values
             * @description Current config values (non-sensitive)
             */
            current_values: {
                [key: string]: unknown;
            };
            /**
             * Description
             * @description Tool description
             */
            description: string;
            /**
             * Display Name
             * @description Human-readable tool name
             */
            display_name: string;
            /**
             * Enabled
             * @description Whether tool is enabled
             * @default true
             */
            enabled: boolean;
            /**
             * Is Multi Provider
             * @description Whether this is a multi-provider tool
             * @default false
             */
            is_multi_provider: boolean;
            /**
             * Is Ready
             * @description Whether tool is configured and ready
             * @default true
             */
            is_ready: boolean;
            /**
             * Name
             * @description Tool name
             */
            name: string;
            /**
             * Providers
             * @description Available providers
             */
            providers: components["schemas"]["ToolProviderInfo"][];
            /**
             * Revision
             * @description Opaque settings snapshot revision
             */
            revision: string;
            /**
             * Version
             * @description Tool version
             * @default 1.0.0
             */
            version: string;
        };
        /**
         * ToolConfigSpecResponse
         * @description Tool config spec for API response
         */
        ToolConfigSpecResponse: {
            /**
             * Default
             * @description Default value
             * @default null
             */
            default: unknown | null;
            /**
             * Description
             * @description Config item description
             * @default
             */
            description: string;
            /**
             * Enum
             * @description Enum values for selection
             * @default null
             */
            enum: unknown[] | null;
            /**
             * Is Template
             * @description Whether this is a template path (e.g., providers.{provider}.api_key)
             * @default false
             */
            is_template: boolean;
            /**
             * Path
             * @description Config path (relative to tool namespace)
             */
            path: string;
            /**
             * Placeholder
             * @description Input placeholder hint
             * @default null
             */
            placeholder: string | null;
            /**
             * Providers
             * @description Providers that this spec applies to
             * @default null
             */
            providers: string[] | null;
            /**
             * Read Only
             * @description Cannot be changed
             * @default false
             */
            read_only: boolean;
            /**
             * Required
             * @description Whether this config is required
             * @default false
             */
            required: boolean;
            /**
             * Sensitive
             * @description Can be set but not read
             * @default false
             */
            sensitive: boolean;
            /**
             * Type
             * @description Config value type
             * @default string
             * @enum {string}
             */
            type: "string" | "integer" | "float" | "boolean" | "array" | "object";
        };
        /**
         * ToolParameter
         * @description Tool parameter definition.
         */
        ToolParameter: {
            /**
             * @description Array item type when parameter type is array
             * @default null
             */
            array_item_type: components["schemas"]["ParameterType"] | null;
            /**
             * Default
             * @description Default value
             * @default null
             */
            default: unknown;
            /**
             * Description
             * @description Parameter description
             */
            description: string;
            /**
             * Enum
             * @description Enum values
             * @default null
             */
            enum: unknown[] | null;
            /**
             * Max Value
             * @description Maximum value (numeric)
             * @default null
             */
            max_value: number | null;
            /**
             * Min Value
             * @description Minimum value (numeric)
             * @default null
             */
            min_value: number | null;
            /**
             * Name
             * @description Parameter name
             */
            name: string;
            /**
             * Required
             * @description Whether required
             * @default false
             */
            required: boolean;
            /** @description Parameter type */
            type: components["schemas"]["ParameterType"];
        };
        /**
         * ToolProviderInfo
         * @description Provider information for multi-provider tools
         */
        ToolProviderInfo: {
            /**
             * Display Name
             * @description Human-readable provider name
             */
            display_name: string;
            /**
             * Is Ready
             * @description Whether provider is configured and ready
             */
            is_ready: boolean;
            /**
             * Name
             * @description Provider identifier
             */
            name: string;
            /**
             * Required Config
             * @description Required config paths
             */
            required_config: string[];
        };
        /**
         * ToolsListResponse
         * @description Tools list response with config info
         */
        ToolsListResponse: {
            /**
             * Tools
             * @description List of tools with config info
             */
            tools: components["schemas"]["ToolConfigResponse"][];
            /**
             * Total
             * @description Total number of tools
             */
            total: number;
        };
        /** UserPreferencesModel */
        UserPreferencesModel: {
            /**
             * Allow Ask In Background
             * @default false
             */
            allow_ask_in_background: boolean;
            /**
             * Allow Interjection
             * @default false
             */
            allow_interjection: boolean;
            /**
             * Allow Media Grounding For Conversation
             * @default true
             */
            allow_media_grounding_for_conversation: boolean;
            /**
             * Ambient Ip Location Enabled
             * @default false
             */
            ambient_ip_location_enabled: boolean;
            /**
             * Communication Language
             * @default auto
             * @enum {string}
             */
            communication_language: "auto" | "zh" | "en";
            /**
             * Conversation Rhythm Enabled
             * @default true
             */
            conversation_rhythm_enabled: boolean;
            /** Default Chat Workspace Path */
            default_chat_workspace_path: string | null;
            /** Delivery Targets */
            delivery_targets: components["schemas"]["EndpointRef"][];
            /**
             * Developer Mode
             * @description Enable developer and operator views across navigation and settings.
             * @default false
             */
            developer_mode: boolean;
            /**
             * First Conversation Completed
             * @description Legacy onboarding state retained for existing saved preferences. The chat UI no longer uses it to show starter prompts.
             * @default false
             */
            first_conversation_completed: boolean;
            /**
             * Language
             * @default zh
             */
            language: string;
            /**
             * Manual Entry Weather Enrichment Enabled
             * @default false
             */
            manual_entry_weather_enrichment_enabled: boolean;
            /**
             * Onboarding Completed
             * @default false
             */
            onboarding_completed: boolean;
            /**
             * Scenario
             * @default null
             */
            scenario: string | null;
            /**
             * Streaming Chat Enabled
             * @default false
             */
            streaming_chat_enabled: boolean;
            /**
             * Suggestion Dismissals
             * @description Map of dedupe_key → DismissalRecord. The signal matcher filters out any candidate whose dedupe_key appears here and whose TTL (based on kind) has not yet expired.
             */
            suggestion_dismissals: {
                [key: string]: components["schemas"]["DismissalRecord"];
            };
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export type operations = Record<string, never>;

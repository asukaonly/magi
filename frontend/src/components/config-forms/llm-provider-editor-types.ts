import type {
  LLMConfig,
  LLMProviderConfig,
  LLMProviderRegistry,
  LLMScenario,
  TestLLMProviderConnectionResponse,
} from '@/api/modules/config';

export interface LLMProviderConfigurationSectionProps {
  registry: LLMProviderRegistry;
  value: LLMConfig;
  activeProviderId: string;
  quickMode?: boolean;
  surface?: 'onboarding' | 'settings';
  showSectionIntro?: boolean;
  scenarioReferences: Record<string, LLMScenario[]>;
  customProviderDefaults?: LLMProviderConfig | null;
  onActiveProviderChange: (providerId: string) => void;
  onProviderChange: (providerId: string, updater: (provider: LLMProviderConfig) => void) => void;
  onSetProvider: (providerId: string, provider: LLMProviderConfig) => void;
  onRemoveProvider: (providerId: string) => void;
  onAddProviderModel: (providerId: string, model: string, kind: 'chat' | 'embedding') => void;
  onRemoveProviderModel: (providerId: string, model: string) => void;
  onProviderDefaultModelChange: (providerId: string, model: string) => void;
  onDiscoverProviderModels: (providerId: string, provider?: LLMProviderConfig) => Promise<string[] | undefined>;
  onResolveDraftProviderPreview: (providerId: string, provider: LLMProviderConfig) => Promise<LLMProviderRegistry | null>;
  providerDiscoveryState: Record<string, { loading: boolean; error: string | null }>;
  onTestProviderConnection: (providerId: string, model: string, provider?: LLMProviderConfig) => void;
  providerTestState: Record<
    string,
    {
      loading: boolean;
      error: string | null;
      result: TestLLMProviderConnectionResponse | null;
    }
  >;
}

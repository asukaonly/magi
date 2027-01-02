import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';
import '@/index.css';
import '@/i18n';
import { apiClient } from '@/api/client';
import {
  configApi, DEFAULT_LLM_CAPABILITIES, DEFAULT_LLM_CUSTOM_PROVIDER_META,
  DEFAULT_LLM_LIMITS, DEFAULT_SYSTEM_CONFIG, type LLMProviderCatalog,
} from '@/api/modules/config';
import { createProviderFromTemplate } from '@/components/config-forms/llm-provider-draft';
import OnboardingFlow from '@/components/onboarding/OnboardingFlow';
import { setCenterStorageScope } from '@/runtime/center-storage';
import { useThemeStore } from '@/stores/theme';

const onboarding = location.search === '?onboarding';
const catalog: LLMProviderCatalog = {
  shadowed_templates: {},
  providers: [{
    id: 'openai', provider_type: 'openai', display_name: 'OpenAI', source: 'builtin',
    default_model: 'primary', default_classify_model: 'fast', default_base_url: 'https://fixture.invalid',
    resolved_chat_models: ['primary', 'fast'].map(id => ({
      id, source: 'builtin', hidden: false, preferred: id === 'primary',
      input_modalities: ['text'], output_modalities: ['text'],
      capabilities: DEFAULT_LLM_CAPABILITIES, limits: DEFAULT_LLM_LIMITS,
    })),
  }],
};
configApi.resolveLLMProviderCatalog = configApi.getLLMProviderCatalog = async () => structuredClone(catalog);
configApi.getLLMCustomProviderTemplate = async () => ({
  template: DEFAULT_LLM_CUSTOM_PROVIDER_META,
  defaults: createProviderFromTemplate(null, undefined, 'Custom'),
});
const counters = document.documentElement.dataset;
counters.checks = counters.saves = '0';
configApi.testLLMProviderConnection = async ({ model }) => {
  counters.checks = String(Number(counters.checks) + 1);
  if (!onboarding) {
    await new Promise<void>(resolve => window.addEventListener('finish-check', () => resolve(), { once: true }));
  }
  return { model, latency_ms: 42, preview: 'fixture-' + model };
};

if (onboarding) {
  apiClient.defaults.adapter = async request => ({
    config: request, status: 200, statusText: 'OK', headers: {},
    data: { success: true, data: request.url === '/system-suggestions/installable'
      ? { items: [], catalog_mode: 'full' } : [] },
  });
  const config = { ...DEFAULT_SYSTEM_CONFIG, revision: 'a'.repeat(64) };
  configApi.updateOnboardingDraft = async ({ llm }) => {
    counters.saves = String(Number(counters.saves) + 1);
    return { success: true, message: 'ok', data: { ...config, llm, revision: 'b'.repeat(64) } };
  };
  setCenterStorageScope('provider-test', '1');
  useThemeStore.getState().setMode('system', { persist: false });
  createRoot(document.getElementById('root')!).render(
    <MemoryRouter><OnboardingFlow initialConfig={config} /></MemoryRouter>,
  );
} else {
  await import('./settings');
}

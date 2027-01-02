import { useOnboardingLlmSetup } from '@/components/onboarding/useOnboardingLlmSetup';
import { memoryApi } from '@/api/modules/memory';
import { useLocalEmbeddingActivation } from '@/hooks/useLocalEmbeddingActivation';
import { getMemoryModelStatus } from '@/components/onboarding/memoryModelStatus';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { configApi, DEFAULT_SYSTEM_CONFIG, type LLMConfig, type LLMProviderCatalog } from '@/api/modules/config';
import {
  localEmbeddingApi,
  RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
} from '@/api/modules/local-embedding';
import {
  LLMSetupStep,
  type LLMConnectionTestState,
} from '@/components/onboarding/LLMSetupStep';

const { reducedMotionMock } = vi.hoisted(() => ({
  reducedMotionMock: vi.fn(() => false),
}));

vi.mock('framer-motion', async (importOriginal) => {
  const actual = await importOriginal<typeof import('framer-motion')>();
  return {
    ...actual,
    useReducedMotion: () => reducedMotionMock(),
  };
});

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const chatCapabilities = {
  vision: false,
  image_output: false,
  tool_calling: true,
  reasoning: true,
};

const embeddingCapabilities = {
  vision: false,
  image_output: false,
  tool_calling: false,
  reasoning: false,
  embedding: true,
};

function catalog() {
  return {
    providers: [
      {
        id: 'openai',
        provider_type: 'openai',
        source: 'builtin' as const,
        display_name: 'OpenAI',
        default_model: 'gpt-4o',
        default_classify_model: 'gpt-4o-mini',
        default_base_url: 'https://api.openai.com/v1',
        api_format: 'openai' as const,
        resolved_chat_models: [
          {
            id: 'gpt-4o',
            capabilities: chatCapabilities,
            limits: {},
            hidden: false,
            preferred: true,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['text'],
          },
          {
            id: 'gpt-4o-mini',
            capabilities: chatCapabilities,
            limits: {},
            hidden: false,
            preferred: false,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['text'],
          },
        ],
        resolved_embedding_models: [
          {
            id: 'text-embedding-3-small',
            dimensions: [1536],
            capabilities: embeddingCapabilities,
            hidden: false,
            preferred: true,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['embedding'],
          },
        ],
      },
      {
        id: 'anthropic',
        provider_type: 'anthropic',
        source: 'builtin' as const,
        display_name: 'Anthropic',
        default_model: 'claude-sonnet-4-5',
        default_classify_model: 'claude-haiku-4-5',
        default_base_url: 'https://api.anthropic.com/v1',
        api_format: 'anthropic' as const,
        resolved_chat_models: [
          {
            id: 'claude-sonnet-4-5',
            capabilities: chatCapabilities,
            limits: {},
            hidden: false,
            preferred: true,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['text'],
          },
          {
            id: 'claude-haiku-4-5',
            capabilities: chatCapabilities,
            limits: {},
            hidden: false,
            preferred: false,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['text'],
          },
        ],
        resolved_embedding_models: [],
      },
      {
        id: 'glm',
        provider_type: 'glm',
        source: 'builtin' as const,
        display_name: 'Z.ai',
        default_model: 'glm-5',
        default_classify_model: 'glm-5',
        default_base_url: 'https://open.bigmodel.cn/api/paas/v4',
        api_format: 'openai' as const,
        resolved_chat_models: [
          {
            id: 'glm-5',
            capabilities: chatCapabilities,
            limits: {},
            hidden: false,
            preferred: true,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['text'],
          },
        ],
        resolved_embedding_models: [
          {
            id: 'embedding-3',
            dimensions: [1024],
            capabilities: embeddingCapabilities,
            hidden: false,
            preferred: true,
            source: 'builtin' as const,
            input_modalities: ['text'],
            output_modalities: ['embedding'],
          },
        ],
        plans: [
          {
            id: 'codeplan',
            display_name: 'Z.ai CodePlan',
            default_model: 'glm-5',
            default_classify_model: 'glm-5-code',
            default_base_url: 'https://open.bigmodel.cn/api/coding/paas/v4',
            endpoints: [
              {
                id: 'china',
                label: 'China',
                country: 'China',
                base_url: 'https://open.bigmodel.cn/api/coding/paas/v4',
                api_format: 'openai' as const,
              },
              {
                id: 'global',
                label: 'Global',
                base_url: 'https://api.z.ai/api/coding/paas/v4',
                api_format: 'openai' as const,
              },
            ],
            embedding_models: [],
            image_generation_models: [],
            resolved_chat_models: [
              {
                id: 'glm-5',
                capabilities: chatCapabilities,
                limits: {},
                hidden: false,
                preferred: true,
                source: 'builtin' as const,
                input_modalities: ['text'],
                output_modalities: ['text'],
              },
              {
                id: 'glm-5-code',
                capabilities: chatCapabilities,
                limits: {},
                hidden: false,
                preferred: false,
                source: 'builtin' as const,
                input_modalities: ['text'],
                output_modalities: ['text'],
              },
            ],
            resolved_embedding_models: [],
            resolved_image_generation_models: [],
          },
        ],
      },
    ],
  };
}

function customTemplate() {
  return {
    template: {
      enabled: true,
      display_name: 'Custom Provider',
      fields: {
        api_format: { visible: true, required: true, options: ['openai', 'anthropic'] },
      },
      capabilities: {
        vision: false,
        image_output: false,
        tool_calling: true,
        reasoning: true,
        embedding: false,
      },
      limits: {},
      provider_options_example: {},
    },
    defaults: {
      enabled: true,
      provider_type: 'custom',
      display_name: 'Custom Provider',
      api_key: '',
      base_url: '',
      services: {
        chat: { enabled: true, api_key: '', base_url: '' },
        embedding: { enabled: false, api_key: '', base_url: '' },
        image_generation: { enabled: false, api_key: '', base_url: '', timeout: 180, native_protocol: null },
        asr: { enabled: false, model: null, timeout: 90 },
        tts: { enabled: false, api_key: '', base_url: '', protocol: 'openai' as const },
      },
      api_format: 'openai' as const,
      custom_models: [],
      custom_default_model: '',
      model_metadata_overrides: {},
    },
  };
}

function emptyValue(): LLMConfig {
  return structuredClone(DEFAULT_SYSTEM_CONFIG.llm);
}

function Harness({
  initial = emptyValue(),
  memory = DEFAULT_SYSTEM_CONFIG.memory,
  onValid,
  onChangeSpy,
  connectionTestState = { loading: false, error: null, result: null },
  onTestConnection = async () => true,
}: {
  initial?: LLMConfig;
  memory?: typeof DEFAULT_SYSTEM_CONFIG.memory;
  onValid?: (valid: boolean) => void;
  onChangeSpy?: (value: LLMConfig) => void;
  connectionTestState?: LLMConnectionTestState;
  onTestConnection?: (force?: boolean) => Promise<boolean>;
}) {
  const { value, change, hasProviderDraft } = useOnboardingLlmSetup(initial);
  const local = useLocalEmbeddingActivation();
  return (
    <LLMSetupStep
      value={value}
      hasProviderDraft={hasProviderDraft}
      memoryModelStatus={getMemoryModelStatus(value, memory)}
      localEmbedding={local}
      onValid={onValid}
      connectionTestState={connectionTestState}
      onTestConnection={onTestConnection}
      onChange={(next) => {
        onChangeSpy?.(next);
        change(next);
      }}
    />
  );
}

describe('LLMSetupStep', () => {
  beforeEach(() => {
    reducedMotionMock.mockReturnValue(false);
    vi.spyOn(configApi, 'resolveLLMProviderCatalog').mockResolvedValue(catalog() as any);
    vi.spyOn(configApi, 'getLLMCustomProviderTemplate').mockResolvedValue(customTemplate() as any);
    vi.spyOn(configApi, 'testLLMProviderConnection').mockResolvedValue({
      model: 'gpt-4o',
      latency_ms: 42,
      preview: 'hello',
    });
  });

  it('shows the provider picker before displaying connection settings', async () => {
    render(<Harness />);
    expect(await screen.findByTestId('llm-setup-provider-openai')).toBeInTheDocument();
    expect(screen.getByTestId('llm-setup-provider-custom')).toBeInTheDocument();
    expect(screen.queryByTestId('llm-setup-core-model')).not.toBeInTheDocument();
  });

  it('renders provider cards with only icon and name copy', async () => {
    render(<Harness />);

    const openAiCard = await screen.findByTestId('llm-setup-provider-openai');

    expect(openAiCard).toHaveTextContent('llm.providers.openai.name');
    expect(openAiCard).not.toHaveTextContent('llm.providers.openai.desc');
  });

  it('collapses the provider grid into a selected-provider summary', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const openAiCard = await screen.findByTestId('llm-setup-provider-openai');
    expect(openAiCard).toHaveAttribute('aria-pressed', 'false');
    expect(openAiCard).not.toHaveClass('border');

    await user.click(openAiCard);

    const providerSummary = await screen.findByTestId('llm-setup-provider-summary');
    expect(providerSummary).toHaveTextContent(
      'llm.providers.openai.name',
    );
    expect(providerSummary).not.toHaveClass('rounded-xl', 'bg-accent/75');
    expect(within(providerSummary).getByTestId('llm-provider-icon-openai')).toHaveClass(
      'rounded-sm',
      'shadow-none',
    );
    expect(screen.getByRole('button', { name: 'llmSetup.changeProvider' })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByTestId('llm-setup-provider-anthropic')).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'llmSetup.changeProvider' }));
    const selectedOpenAiCard = await screen.findByTestId('llm-setup-provider-openai');
    expect(selectedOpenAiCard).toHaveAttribute('aria-pressed', 'true');
    // 选中态:中性纸面 + 低调的 primary 细描边(不再用彩色填充)。
    expect(selectedOpenAiCard).toHaveClass(
      'bg-card',
      'shadow-[inset_0_0_0_1px_hsl(var(--primary)/0.38)]',
    );
  });

  it('returns to the current setup without losing entered credentials', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    await user.type(await screen.findByTestId('llm-setup-api-key'), 'sk-kept');
    await user.click(screen.getByRole('button', { name: 'llmSetup.changeProvider' }));
    await user.click(await screen.findByRole('button', { name: 'llmSetup.backToProviderConfig' }));

    expect(await screen.findByTestId('llm-setup-api-key')).toHaveValue('sk-kept');
  });

  it('preserves a draft when reselecting a provider or cancelling, then switches without reusing credentials', async () => {
    const user = userEvent.setup();
    const onChangeSpy = vi.fn();
    render(<Harness onChangeSpy={onChangeSpy} />);
    const select = async (id: string) => {
      await user.click(screen.getByTestId('llm-setup-provider-change'));
      await user.click(await screen.findByTestId('llm-setup-provider-' + id));
    };

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    await user.type(await screen.findByTestId('llm-setup-api-key'), 'fixture-key');
    onChangeSpy.mockClear();
    await select('openai');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByTestId('llm-setup-api-key')).toHaveValue('fixture-key');

    await select('anthropic');
    const prompt = await screen.findByRole('dialog', { name: 'llmSetup.switchProviderTitle' });
    expect(prompt).not.toHaveTextContent('fixture-key');
    expect(within(prompt).getByRole('button', { name: 'llmSetup.backToProviderConfig' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(await screen.findByTestId('llm-setup-api-key')).toHaveValue('fixture-key');
    await waitFor(() => expect(screen.getByTestId('llm-setup-api-key')).toHaveFocus());
    expect(onChangeSpy).not.toHaveBeenCalled();

    await select('anthropic');
    const confirmation = await screen.findByRole('dialog');
    await user.click(within(confirmation).getByRole('button', { name: 'llmSetup.changeProvider' }));
    expect(await screen.findByTestId('llm-setup-api-key')).toHaveValue('');
    expect(screen.getByTestId('llm-setup-base-url')).toHaveValue('https://api.anthropic.com/v1');
    expect(onChangeSpy).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(onChangeSpy.mock.calls)).not.toContain('fixture-key');

    await select('openai');
    expect(await screen.findByTestId('llm-setup-api-key')).toHaveValue('');
  });

  it('guards endpoint edits even when a provider has no key', async () => {
    const user = userEvent.setup();
    reducedMotionMock.mockReturnValue(true);
    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    const endpoint = await screen.findByTestId('llm-setup-base-url');
    await user.clear(endpoint);
    await user.type(endpoint, 'https://example.test');
    await user.click(screen.getByTestId('llm-setup-provider-change'));
    await user.click(await screen.findByTestId('llm-setup-provider-anthropic'));
    const prompt = await screen.findByRole('dialog');
    await user.click(within(prompt).getByRole('button', { name: 'llmSetup.backToProviderConfig' }));
    expect(await screen.findByTestId('llm-setup-base-url')).toHaveValue('https://example.test');
  });

  it('switches without confirmation after key, model and endpoint edits are undone', async () => {
    const user = userEvent.setup();
    reducedMotionMock.mockReturnValue(true);
    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    const key = await screen.findByTestId('llm-setup-api-key');
    await user.type(key, 'fixture-key');
    await user.clear(key);
    const endpoint = screen.getByTestId('llm-setup-base-url');
    await user.type(endpoint, 'x{Backspace}');
    const model = screen.getByRole('button', { name: 'llmSetup.coreModelLabel' });
    await user.click(model);
    await user.click(screen.getByRole('button', { name: 'gpt-4o-mini' }));
    await user.click(model);
    await user.click(screen.getByRole('button', { name: 'gpt-4o' }));
    await user.click(screen.getByTestId('llm-setup-provider-change'));
    await user.click(await screen.findByTestId('llm-setup-provider-anthropic'));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByTestId('llm-setup-provider-summary')).toHaveTextContent('llm.providers.anthropic.name');
  });

  it('guards a custom display name alone and releases the guard when the name is restored', async () => {
    const user = userEvent.setup();
    reducedMotionMock.mockReturnValue(true);
    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-custom'));
    await user.type(await screen.findByTestId('llm-setup-custom-name'), 'x');
    const switchToOpenAi = async () => {
      await user.click(screen.getByTestId('llm-setup-provider-change'));
      await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    };
    await switchToOpenAi();
    const prompt = await screen.findByRole('dialog', { name: 'llmSetup.switchProviderTitle' });
    expect(prompt).toHaveTextContent('llmSetup.switchProviderBody');
    await user.keyboard('{Escape}');
    await user.type(await screen.findByTestId('llm-setup-custom-name'), '{End}{Backspace}');
    await switchToOpenAi();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByTestId('llm-setup-provider-summary')).toHaveTextContent('llm.providers.openai.name');
  });

  it('keeps provider switching usable when motion is reduced', async () => {
    const user = userEvent.setup();
    reducedMotionMock.mockReturnValue(true);
    render(<Harness />);

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    expect(await screen.findByTestId('llm-setup-provider-summary')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'llmSetup.changeProvider' }));
    expect(await screen.findByTestId('llm-setup-provider-anthropic')).toBeInTheDocument();
  });

  it('uses compact single-line provider cards after descriptions are removed', async () => {
    render(<Harness />);

    const openAiCard = await screen.findByTestId('llm-setup-provider-openai');

    expect(openAiCard).toHaveClass('min-h-[64px]');
    expect(openAiCard).toHaveClass('items-center');
    expect(openAiCard).not.toHaveClass('min-h-[96px]');
    expect(openAiCard).not.toHaveClass('items-start');
  });

  it('reports valid once a builtin provider has an API key', async () => {
    const user = userEvent.setup();
    const onValid = vi.fn();
    const onChangeSpy = vi.fn();
    render(<Harness onValid={onValid} onChangeSpy={onChangeSpy} />);

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    expect(onValid).toHaveBeenLastCalledWith(false);

    await user.type(screen.getByTestId('llm-setup-api-key'), 'sk-test');
    await waitFor(() => expect(onValid).toHaveBeenLastCalledWith(true));

    const latest = onChangeSpy.mock.calls[onChangeSpy.mock.calls.length - 1]?.[0] as LLMConfig;
    expect(latest.providers.openai.api_key).toBe('sk-test');
    for (const [name, service] of Object.entries(latest.providers.openai.services)) {
      if (name === 'asr') { expect(service.api_key).toBe(''); continue; }
      expect(service.api_key).toBe('sk-test');
    }
    expect(latest.selections.core.model).toBe('gpt-4o');
    expect(latest.selections.auxiliary.model).toBe('gpt-4o-mini');
  });

  it('clears every recovered service credential from the single onboarding key field', async () => {
    const user = userEvent.setup();
    const initial = emptyValue();
    initial.providers.openai = {
      enabled: true,
      provider_type: 'openai',
      display_name: 'OpenAI',
      provider_plan: null,
      api_key: '***',
      base_url: 'https://api.openai.com/v1',
      services: {
        chat: { enabled: true, api_key: '***', base_url: '' },
        embedding: { enabled: true, api_key: '***', base_url: '' },
        image_generation: {
          enabled: true,
          api_key: '***',
          base_url: '',
          timeout: 180,
          native_protocol: null,
        },
        asr: { enabled: false, model: null, timeout: 90 },
        tts: {
          enabled: true,
          api_key: '***',
          base_url: '',
          protocol: 'openai',
        },
      },
      api_format: 'openai' as const,
      custom_models: [],
      custom_default_model: '',
      model_metadata_overrides: {},
    };
    initial.selections.core.provider_id = 'openai';
    initial.selections.core.model = 'gpt-4o';
    const onChangeSpy = vi.fn();
    render(<Harness initial={initial} onChangeSpy={onChangeSpy} />);

    const input = await screen.findByTestId('llm-setup-api-key');
    await user.clear(input);

    const latest = onChangeSpy.mock.calls[onChangeSpy.mock.calls.length - 1]?.[0] as LLMConfig;
    expect(latest.providers.openai.api_key).toBe('');
    for (const [name, service] of Object.entries(latest.providers.openai.services)) {
      if (name === 'asr') { expect(service.api_key).toBe(''); continue; }
      expect(service.api_key).toBe('');
    }
  });

  it('tests the selected provider from onboarding before continuing', async () => {
    const user = userEvent.setup();
    const onTestConnection = vi.fn().mockResolvedValue(true);
    render(<Harness onTestConnection={onTestConnection} />);

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    await user.type(screen.getByTestId('llm-setup-api-key'), 'sk-test');
    await user.click(screen.getByRole('button', { name: 'llmSetup.verifyConnection' }));

    await waitFor(() => expect(onTestConnection).toHaveBeenCalledWith(true));
  });

  it('renders a successful connection result owned by the onboarding flow', async () => {
    const user = userEvent.setup();
    render(
      <Harness
        connectionTestState={{
          loading: false,
          error: null,
          result: { model: 'gpt-4o', latency_ms: 42, preview: 'hello' },
        }}
      />,
    );

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    expect(await screen.findByText('llm.providerConfiguration.testSuccess')).toBeInTheDocument();
  });

  it('supports keyless OpenAI-compatible relay setup with base URL and model ID', async () => {
    const user = userEvent.setup();
    const onValid = vi.fn();
    const onChangeSpy = vi.fn();
    render(<Harness onValid={onValid} onChangeSpy={onChangeSpy} />);

    await user.click(await screen.findByTestId('llm-setup-provider-custom'));
    await user.type(screen.getByTestId('llm-setup-base-url'), 'http://localhost:3000/v1');
    await user.type(screen.getByTestId('llm-setup-custom-model'), 'gpt-4o-mini');

    await waitFor(() => expect(onValid).toHaveBeenLastCalledWith(true));
    const latest = onChangeSpy.mock.calls[onChangeSpy.mock.calls.length - 1]?.[0] as LLMConfig;
    expect(latest.providers.custom.provider_type).toBe('custom');
    expect(latest.providers.custom.api_key).toBe('');
    expect(latest.providers.custom.base_url).toBe('http://localhost:3000/v1');
    expect(latest.providers.custom.custom_models).toEqual(['gpt-4o-mini']);
    expect(latest.selections.core.model).toBe('gpt-4o-mini');
    expect(latest.selections.auxiliary.model).toBe('gpt-4o-mini');
  });

  it('keeps a custom fast model independent until cleared, including with a shared prefix', async () => {
    const user = userEvent.setup();
    const onValid = vi.fn();
    const onChangeSpy = vi.fn();
    const latest = () => onChangeSpy.mock.lastCall?.[0] as LLMConfig;
    render(<Harness onChangeSpy={onChangeSpy} onValid={onValid} />);
    await user.click(await screen.findByTestId('llm-setup-provider-custom'));
    await user.type(screen.getByTestId('llm-setup-base-url'), 'http://localhost:3000/v1');
    const core = screen.getByTestId('llm-setup-custom-model');
    await user.type(core, 'local');
    const fast = screen.getByLabelText('llmSetup.fastModelLabel');
    await user.clear(fast);
    await user.type(fast, 'local-small');
    expect(latest().selections.auxiliary.model).toBe('local-small');

    await user.clear(core);
    expect(core).toHaveValue('');
    expect(onValid).toHaveBeenLastCalledWith(false);
    await user.type(core, 'local-pro');
    expect(latest().providers.custom.custom_models).toEqual(['local-pro', 'local-small']);
    await user.clear(fast);
    expect(latest().selections.auxiliary.model).toBe('local-pro');
    await user.type(core, '-v2');
    expect(latest().providers.custom.custom_models).toEqual(['local-pro-v2']);
    expect(latest().selections.auxiliary.model).toBe('local-pro-v2');
  });

  it('keeps required custom settings visible when optional model settings are hidden', async () => {
    const user = userEvent.setup();
    reducedMotionMock.mockReturnValue(true);
    render(<Harness />);

    await user.click(await screen.findByTestId('llm-setup-provider-custom'));

    const baseUrl = screen.getByTestId('llm-setup-base-url');
    const coreModel = screen.getByTestId('llm-setup-custom-model');
    const apiKey = screen.getByTestId('llm-setup-api-key');
    expect(baseUrl.compareDocumentPosition(coreModel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(coreModel.compareDocumentPosition(apiKey) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId('llm-setup-custom-name')).toBeVisible();
    expect(screen.getByTestId('llm-setup-custom-name')).toHaveValue('llmSetup.customRelayTitle');
    expect(screen.getByRole('combobox', { name: 'llmSetup.apiFormatLabel' })).toBeVisible();
    expect(screen.getByTestId('llm-setup-custom-fast-model')).toBeVisible();

    const verifyConnection = screen.getByRole('button', { name: 'llmSetup.verifyConnection' });
    expect(verifyConnection).toHaveClass('bg-muted/45');
    expect(verifyConnection).not.toHaveClass('border');

    await user.click(screen.getByTestId('llm-setup-advanced-toggle'));
    expect(screen.getByTestId('llm-setup-custom-name')).not.toBeVisible();
    expect(screen.getByTestId('llm-setup-custom-fast-model')).not.toBeVisible();
    expect(screen.getByRole('combobox', { name: 'llmSetup.apiFormatLabel' })).toBeVisible();
    expect(baseUrl).toBeVisible();
    expect(coreModel).toBeVisible();
    expect(apiKey).toBeVisible();
  });

  it('requires an API key when a custom provider uses the Anthropic format', async () => {
    const user = userEvent.setup();
    const onValid = vi.fn();
    render(<Harness onValid={onValid} />);

    await user.click(await screen.findByTestId('llm-setup-provider-custom'));
    await user.type(screen.getByTestId('llm-setup-base-url'), 'https://anthropic-relay.example.com');
    await user.type(screen.getByTestId('llm-setup-custom-model'), 'claude-local');
    await user.click(screen.getByRole('combobox', { name: 'llmSetup.apiFormatLabel' }));
    await user.click(await screen.findByRole('option', { name: 'llm.apiFormatOptions.anthropic' }));

    await waitFor(() => {
      expect(onValid).toHaveBeenLastCalledWith(false);
    });
    expect(screen.getByText('llmSetup.apiKeyLabel')).toBeInTheDocument();
    expect(screen.queryByText('llmSetup.apiKeyOptionalLabel')).not.toBeInTheDocument();

    await user.type(screen.getByTestId('llm-setup-api-key'), 'relay-key');
    await waitFor(() => {
      expect(onValid).toHaveBeenLastCalledWith(true);
    });
  });

  it('shows the active models and endpoint by default and preserves edits across collapse', async () => {
    const user = userEvent.setup();
    reducedMotionMock.mockReturnValue(true);
    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-openai'));

    const toggle = screen.getByTestId('llm-setup-advanced-toggle');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const core = screen.getByTestId('llm-setup-core-model');
    const fast = screen.getByTestId('llm-setup-fast-model');
    const address = screen.getByTestId('llm-setup-base-url');
    expect(core).toBeVisible();
    expect(core).toHaveTextContent('gpt-4o');
    expect(fast).toBeVisible();
    expect(fast).toHaveTextContent('gpt-4o-mini');
    expect(address).toBeVisible();
    expect(address).toHaveValue('https://api.openai.com/v1');

    await user.clear(address);
    await user.type(address, 'https://relay.example.com/v1');
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(core).not.toBeVisible();
    expect(fast).not.toBeVisible();
    expect(address).not.toBeVisible();
    expect(screen.getByTestId('llm-setup-api-key')).toBeVisible();
    await user.click(toggle);
    expect(address).toHaveValue('https://relay.example.com/v1');
    expect(address).toBeVisible();
  });

  it('starts a different provider expanded and hides its secret', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    await user.click(screen.getByTestId('llm-setup-advanced-toggle'));
    await user.click(screen.getByRole('button', { name: 'llm.providerConfiguration.showKey' }));
    expect(screen.getByTestId('llm-setup-api-key')).toHaveAttribute('type', 'text');
    await user.click(screen.getByTestId('llm-setup-provider-change'));
    await user.click(await screen.findByTestId('llm-setup-provider-anthropic'));
    await waitFor(() => expect(screen.getByTestId('llm-setup-base-url')).toHaveValue('https://api.anthropic.com/v1'));
    expect(screen.getByTestId('llm-setup-advanced-toggle')).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('llm-setup-api-key')).toHaveAttribute('type', 'password');
  });

  it('switches built-in scenario models through catalog-backed dropdowns', async () => {
    const user = userEvent.setup();
    const onChangeSpy = vi.fn();
    render(<Harness onChangeSpy={onChangeSpy} />);

    await user.click(await screen.findByTestId('llm-setup-provider-openai'));

    const coreModelTrigger = within(screen.getByTestId('llm-setup-core-model')).getByRole('button', {
      name: 'llmSetup.coreModelLabel',
    });
    expect(coreModelTrigger).toHaveTextContent('gpt-4o');
    await user.click(coreModelTrigger);
    await user.click(screen.getByRole('button', { name: 'gpt-4o-mini' }));

    await waitFor(() => {
      const latest = onChangeSpy.mock.calls[onChangeSpy.mock.calls.length - 1]?.[0] as LLMConfig;
      expect(latest.selections.core.model).toBe('gpt-4o-mini');
    });

    const fastModelTrigger = within(screen.getByTestId('llm-setup-fast-model')).getByRole('button', {
      name: 'llmSetup.fastModelLabel',
    });
    expect(fastModelTrigger).toHaveTextContent('gpt-4o-mini');
    await user.click(fastModelTrigger);
    await user.click(screen.getByRole('button', { name: 'gpt-4o' }));

    await waitFor(() => {
      const latest = onChangeSpy.mock.calls[onChangeSpy.mock.calls.length - 1]?.[0] as LLMConfig;
      expect(latest.selections.core.model).toBe('gpt-4o-mini');
      expect(latest.selections.auxiliary.model).toBe('gpt-4o');
    });
  });

  it('explains that selecting an OpenAI embedding model still leaves keyword search on', async () => {
    const user = userEvent.setup();
    const download = vi.spyOn(localEmbeddingApi, 'downloadModel');
    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-openai'));
    expect(await screen.findByText('llmSetup.semanticSearchOff')).toBeInTheDocument();
    expect(screen.getByText('llmSetup.selectedEmbeddingOff')).toBeInTheDocument();
    expect(screen.getByTestId('llm-setup-enable-local-embedding')).toBeEnabled();
    expect(download).not.toHaveBeenCalled();
    download.mockRestore();
  });

  it.each(['remote', 'local'] as const)('does not offer to replace an existing %s mode', async (mode) => {
    const memory = structuredClone(DEFAULT_SYSTEM_CONFIG.memory);
    memory.embedding.mode = mode;
    render(<Harness memory={memory} />);
    await userEvent.setup().click(await screen.findByTestId('llm-setup-provider-openai'));
    expect(screen.queryByTestId('llm-setup-enable-local-embedding')).not.toBeInTheDocument();
    expect(screen.queryByText('llmSetup.semanticSearchOff')).not.toBeInTheDocument();
  });

  it('shows the vector-model row when the selected provider has no native vector model', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(await screen.findByTestId('llm-setup-provider-anthropic'));

    const vectorModelHint = screen.getByTestId('llm-setup-embedding-row');
    expect(vectorModelHint).toBeInTheDocument();
    expect(vectorModelHint).toHaveAttribute('role', 'status');
    expect(vectorModelHint).toHaveClass('bg-secondary/55', 'px-3', 'py-2.5');
    expect(vectorModelHint).not.toHaveClass('border', 'border-amber-200');
    expect(screen.getByText('llmSetup.memoryModelMissingTitle')).toBeInTheDocument();
    expect(screen.getByText('llmSetup.memoryModelMissingBody')).toBeInTheDocument();
  });

  it('warns that a CodePlan billing plan does not include a vector model', async () => {
    const user = userEvent.setup();
    render(<Harness />);

    await user.click(await screen.findByTestId('llm-setup-provider-glm'));
    expect(await screen.findByText('llmSetup.selectedEmbeddingOff')).toBeInTheDocument();

    await user.click(screen.getByText('llm.providerPlans.default'));
    await user.click(await screen.findByText('Z.ai CodePlan'));

    expect(await screen.findByText('llmSetup.memoryModelPlanMissingTitle')).toBeInTheDocument();
    expect(screen.getByText('llmSetup.memoryModelPlanMissingBody')).toBeInTheDocument();
  });

  it('restores standard API defaults and embeddings after resolving a same-ID plan', async () => {
    const user = userEvent.setup();
    const onChangeSpy = vi.fn();
    vi.mocked(configApi.resolveLLMProviderCatalog).mockImplementation(async ({ providers }): Promise<LLMProviderCatalog> => {
      const result = catalog();
      if (!providers.glm?.provider_plan) return { ...result, shadowed_templates: {} };
      const standard = result.providers.find((item) => item.id === 'glm')!;
      const plan = standard.plans![0];
      return {
        providers: [{ ...standard, ...plan, id: 'glm', provider_plan: plan.id }],
        shadowed_templates: { glm: standard },
      };
    });
    render(<Harness onChangeSpy={onChangeSpy} />);
    await user.click(await screen.findByTestId('llm-setup-provider-glm'));
    await user.click(screen.getByText('llm.providerPlans.default'));
    await user.click(await screen.findByText('Z.ai CodePlan'));
    await screen.findByText('llmSetup.memoryModelPlanMissingTitle');
    await user.click(screen.getByText('Z.ai CodePlan'));
    await user.click(await screen.findByText('llm.providerPlans.default'));
    await waitFor(() => {
      const latest = onChangeSpy.mock.calls.at(-1)?.[0] as LLMConfig;
      expect(latest.providers.glm.provider_plan).toBeNull();
      expect(latest.providers.glm.base_url).toBe('https://open.bigmodel.cn/api/paas/v4');
      expect(latest.providers.glm.services.embedding.enabled).toBe(true);
      expect(latest.selections.embedding.model).toBe('embedding-3');
      expect(latest.selections.auxiliary.model).toBe('glm-5');
    });
  });

  it('fills and switches provider plan endpoint base URLs', async () => {
    const user = userEvent.setup();
    const onChangeSpy = vi.fn();
    render(<Harness onChangeSpy={onChangeSpy} />);

    await user.click(await screen.findByTestId('llm-setup-provider-glm'));
    await user.click(screen.getByText('llm.providerPlans.default'));
    await user.click(await screen.findByText('Z.ai CodePlan'));
    await user.click(await screen.findByText('China'));
    await user.click(await screen.findByText('Global'));

    expect(screen.getByTestId('llm-setup-base-url')).toHaveValue(
      'https://api.z.ai/api/coding/paas/v4'
    );

    await waitFor(() => {
      const latest = onChangeSpy.mock.calls[onChangeSpy.mock.calls.length - 1]?.[0] as LLMConfig;
      expect(latest.providers.glm.provider_plan).toBe('codeplan');
      expect(latest.providers.glm.base_url).toBe('https://api.z.ai/api/coding/paas/v4');
    });
  });

  it('enables the recommended local ONNX embedding model with one click and allows retry on failure', async () => {
    const user = userEvent.setup();
    const statusSpy = vi.spyOn(memoryApi, 'getEmbeddingVectorStatus').mockResolvedValue({
      configuration: { mode: 'local', l1_enabled: true, remote_model: null },
      ready_counts: { l1: 0, l2_entities: 0, l2_edges: 0, l3: 0, l4: 0 },
      ready_total: 0,
      active_identities: {
        l1: { layer: 'l1', mode: 'local', text_builder_version: 'v1', hard_key: 'local:test',
          label: 'test', dimension: 512, identity_known: true, provenance: {} },
        l2_entities: null, l2_edges: null, l3: null, l4: null,
      },
    });
    const downloadSpy = vi
      .spyOn(localEmbeddingApi, 'downloadModel')
      .mockRejectedValueOnce(new Error('network error'))
      .mockResolvedValueOnce({
        model_id: RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
        status: 'completed',
        download: null,
        error: null,
      });

    render(<Harness />);
    await user.click(await screen.findByTestId('llm-setup-provider-anthropic'));

    const cta = screen.getByTestId('llm-setup-enable-local-embedding');
    await user.click(cta);

    expect(await screen.findByTestId('llm-setup-local-embedding-failed')).toBeInTheDocument();
    expect(downloadSpy).toHaveBeenNthCalledWith(
      1,
      RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
      undefined,
      { autoEnable: true },
    );

    await user.click(screen.getByTestId('llm-setup-enable-local-embedding'));
    expect(await screen.findByTestId('llm-setup-local-embedding-ready')).toBeInTheDocument();
    expect(screen.queryByText('llmSetup.memoryModelMissingTitle')).not.toBeInTheDocument();
    statusSpy.mockRestore();
    downloadSpy.mockRestore();
  });
});

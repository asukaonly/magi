import { afterEach, describe, expect, it, vi } from 'vitest';
import { cloneLLMConfig } from '@/components/config-forms/llm-form-state';
import examples from '../../../contracts/api/frontend-config-examples.json';
import { api } from '@/api/client';
import { ApiContractError, parseConfigResponse, parseOnboardingStatusResponse, parseOnboardingTemplateResponse } from '@/api/config-contract';
import { configApi, DEFAULT_SYSTEM_CONFIG } from '@/api/modules/config';

afterEach(() => vi.restoreAllMocks());

describe('production configuration contracts', () => {
  it('keeps each scenario’s capabilities, limits and provider options independent', () => {
    const { selections } = DEFAULT_SYSTEM_CONFIG.llm;
    const defaults = Object.values(selections);
    for (const key of ['capabilities', 'limits', 'provider_options'] as const) {
      expect(new Set(defaults.map((item) => item[key])).size).toBe(defaults.length);
    }
    expect(selections.embedding.capabilities.embedding).toBe(true);
    expect(selections.image_generation.capabilities.image_output).toBe(true);
    expect(selections.core.capabilities.embedding).toBe(false);
    expect(selections.core.capabilities.image_output).toBe(false);
  });

  it('reads actual Pydantic serialization including nullable credentials and defaults', () => {
    const response = parseConfigResponse(examples.config);
    expect(response.success).toBe(true);
    expect(response.data?.preferences.communication_language).toBe('auto');
    expect(response.data?.llm.providers.openai.api_key).toBeUndefined();
    expect(response.data?.llm.selections.core.model).toBe('fixture-model');
    expect(response.data?.memory.history_performance).toEqual({ mode: 'auto', cache_mib: null, prewarm: null });
    expect(response.data?.memory.entity_semantic_edges).toEqual({ enabled: false });
    expect(response.data?.memory.reranker.cross_encoder).not.toHaveProperty('variant');
    expect(parseOnboardingStatusResponse(examples.onboardingStatus).data).toEqual({ completed: false });
    expect(parseOnboardingTemplateResponse(examples.onboardingTemplate).data?.config).toEqual(response.data);
  });

  it('validates model-bound reasoning options at the response boundary', () => {
    const fixture = structuredClone(examples.config);
    expect(parseConfigResponse(fixture).data?.llm.core_reasoning).toEqual({
      model_key: 'a'.repeat(64), efforts: ['low', 'high'],
    });
    fixture.data.llm.core_reasoning.efforts.push('unknown');
    expect(() => parseConfigResponse(fixture)).toThrow(ApiContractError);
    fixture.data.llm.core_reasoning.efforts = ['high'];
    expect(() => parseConfigResponse(fixture)).toThrow(ApiContractError);
    fixture.data.llm.core_reasoning.efforts = ['medium', 'high'];
    fixture.data.llm.core_reasoning.model_key = 'invalid';
    expect(() => parseConfigResponse(fixture)).toThrow(ApiContractError);
  });

  it('preserves self-hosted speech and rejects unknown speech protocols', () => {
    const fixture = structuredClone(examples.config);
    const speech = fixture.data.llm.providers.openai.services.tts;
    speech.protocol = 'openai_compatible';
    expect(parseConfigResponse(fixture).data?.llm.providers.openai.services.tts?.protocol).toBe('openai_compatible');
    speech.protocol = 'unsupported';
    expect(() => parseConfigResponse(fixture)).toThrow(ApiContractError);
  });

  it('preserves the optional freeform marker and rejects unknown prompt modes', () => {
    const fixture = structuredClone(examples.config);
    const core = fixture.data.personality.identity_core;
    expect(parseConfigResponse(fixture).data?.personality.identity_core).not.toHaveProperty('prompt_mode');
    Object.assign(core, { prompt_mode: 'freeform', identity_statement: '  Kai\n\n🍃  ' });
    expect(parseConfigResponse(fixture).data?.personality.identity_core).toEqual(core);
    for (const prompt_mode of ['unknown', null]) {
      Object.assign(core, { prompt_mode });
      expect(() => parseConfigResponse(fixture)).toThrow(ApiContractError);
    }
  });

  it.each([
    ['missing envelope', examples.config.data],
    ['missing success data', { ...examples.config, data: null }],
    ['missing required field', { ...examples.config, data: { ...examples.config.data, llm: undefined } }],
    ['wrong nested type', { ...examples.config, data: { ...examples.config.data, network: { ...examples.config.data.network, enabled: 'yes' } } }],
    ['out of range', { ...examples.config, data: { ...examples.config.data, network: { ...examples.config.data.network, port: 70000 } } }],
    ['invalid cache budget', { ...examples.config, data: { ...examples.config.data, memory: { ...examples.config.data.memory, history_performance: { mode: 'speed', prewarm: true, cache_mib: 1025 } } } }],
    ['invalid communication language', { ...examples.config, data: { ...examples.config.data, preferences: { ...examples.config.data.preferences, communication_language: 'default' } } }],
    ['invalid enum', { ...examples.config, data: { ...examples.config.data, memory: { ...examples.config.data.memory, history_behavior: 'erase-everything' } } }],
    ['incomplete selections', { ...examples.config, data: { ...examples.config.data, llm: { ...examples.config.data.llm, selections: {} } } }],
    ['invalid situational shift clamp type', { ...examples.config, data: { ...examples.config.data, personality: { ...examples.config.data.personality, situational_shifts: [{ when: 'urgent outage', shift: 'stay direct', serious_clamp: 'yes' }] } } }],
    ['invalid closeness growth field type', { ...examples.config, data: { ...examples.config.data, personality: { ...examples.config.data.personality, closeness_growth: { familiar: 123, close: '', turning_point: '' } } } }],
  ])('rejects %s without presenting it as empty configuration', (_name, value) => {
    expect(() => parseConfigResponse(value)).toThrow(ApiContractError);
  });

  it('retains explicit server failure instead of manufacturing a successful default', () => {
    expect(parseConfigResponse(examples.failure)).toEqual({ success: false, message: 'Configuration unavailable', data: undefined });
  });

  it('does not include response contents in contract errors', () => {
    const invalid = structuredClone(examples.config);
    invalid.data.llm.providers.openai.provider_type = 'secret-must-not-leak';
    try {
      parseConfigResponse(invalid);
      expect.fail('Expected contract rejection');
    } catch (error) {
      expect(error).toBeInstanceOf(ApiContractError);
      expect(String(error)).not.toContain('secret-must-not-leak');
    }
  });

  it('validates at the API entry before returning to callers', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce(examples.config).mockResolvedValueOnce({ success: true, message: 'OK', data: {} });
    await expect(configApi.get()).resolves.toMatchObject({ success: true, data: { agent: { name: 'magi-agent' } } });
    expect(api.get).toHaveBeenCalledWith('/config/');
    await expect(configApi.get()).rejects.toBeInstanceOf(ApiContractError);
  });

  it('validates save responses and onboarding completion responses', async () => {
    vi.spyOn(api, 'put').mockResolvedValue({ success: true, message: 'OK', data: {} });
    vi.spyOn(api, 'post').mockResolvedValue({ success: true, message: 'OK', data: {} });
    const config = parseConfigResponse(examples.config).data;
    if (!config) throw new Error('Production fixture is missing data');
    await expect(configApi.update(config)).rejects.toBeInstanceOf(ApiContractError);
    await expect(configApi.prepareOnboarding({ revision: 'a'.repeat(64) })).rejects.toBeInstanceOf(ApiContractError);
    await expect(configApi.completeOnboarding({ revision: 'a'.repeat(64) })).rejects.toBeInstanceOf(ApiContractError);
  });

  it('rejects incomplete onboarding responses', () => {
    expect(() => parseOnboardingStatusResponse({ success: true, message: 'OK', data: {} })).toThrow(ApiContractError);
    expect(() => parseOnboardingTemplateResponse({ success: true, message: 'OK', data: null })).toThrow(ApiContractError);
  });

  it('requires a completed receipt and sends only its revision', async () => {
    const fixture = structuredClone(examples.config);
    const post = vi.spyOn(api, 'post').mockResolvedValue(fixture);
    const revision = 'a'.repeat(64);
    await expect(configApi.completeOnboarding({ revision })).rejects.toBeInstanceOf(ApiContractError);
    fixture.data.preferences.onboarding_completed = true;
    await expect(configApi.completeOnboarding({ revision })).resolves.toMatchObject({ success: true });
    expect(post).toHaveBeenLastCalledWith('/config/onboarding-complete', { revision });
  });
});

it('preserves partial pricing rules and rejects invalid rate values', () => {
  const response = parseConfigResponse(examples.config);
  const rates = response.data?.llm.providers.openai.model_metadata_overrides?.['fixture-model'].cost?.rules?.[0].rates;
  expect(rates).toEqual({ input_per_million_tokens: 4 });
  const invalid = structuredClone(examples.config);
  invalid.data.llm.providers.openai.model_metadata_overrides['fixture-model'].cost.rules[0].rates.input_per_million_tokens = -1;
  expect(() => parseConfigResponse(invalid)).toThrow(ApiContractError);
});


it('preserves dedicated diary and compaction recipients through the editable config', () => {
  const fixture = structuredClone(examples.config);
  const core = fixture.data.llm.selections.core;
  Object.assign(fixture.data.llm.selections, {
    context_compact: { ...core, model: 'local-compress' },
    timeline_diary_narrative: { ...core, model: 'local-diary' },
  });
  const parsed = parseConfigResponse(fixture).data!.llm;
  const draft = cloneLLMConfig(parsed);
  draft.selections.core.model = 'other';
  expect(draft.selections.context_compact?.model).toBe('local-compress');
  expect(draft.selections.timeline_diary_narrative?.model).toBe('local-diary');
  expect(draft.selections.context_compact).not.toBe(parsed.selections.context_compact);
});

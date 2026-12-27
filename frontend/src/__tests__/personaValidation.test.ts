import { describe, expect, it } from 'vitest';
import { DEFAULT_PERSONALITY_CONFIG, type PersonalityConfig } from '@/api/modules/personas';
import { isReadyPersonaConfig, validatePersonalityConfig } from '@/utils/personaValidation';
import { createFreeformPersona, FREEFORM_LIMIT } from '@/components/personality/authoring/freeform';
import { bindDisplayName, editImpact } from '@/components/personality/authoring/personaPresentation';

const completeConfig = (): PersonalityConfig => ({
  ...structuredClone(DEFAULT_PERSONALITY_CONFIG),
  name: 'Astra',
  identity_core: {
    identity_statement: 'A grounded local-first assistant persona with a clear point of view and ordinary baseline presence.',
    values_loved: ['clarity'],
    values_rejected: ['performative helpfulness'],
    attention_biases: ['what the user needs first'],
  },
  idiolect: {
    sentence_style: 'Short, warm, and direct.',
    vocab_available: ['steady', 'plainly'],
    vocab_avoided: ['as an AI language model'],
    structural_quirks: ['uses compact paragraphs'],
  },
  registers: {
    chat: { description: 'Daily conversation', behavior: 'Stay ordinary and present.', examples: [] },
    analysis: { description: 'Reasoning', behavior: 'Explain tradeoffs clearly.', examples: [] },
    task: { description: 'Execution', behavior: 'Solve first.', examples: [] },
    emotional: { description: 'Support', behavior: 'Lower sharpness.', examples: [] },
    crisis: { description: 'Urgent help', behavior: 'Safety first.', examples: [] },
  },
  situational_shifts: [
    { when: 'User discusses craft', shift: 'More candid judgment', serious_clamp: false },
    { when: 'Urgent task or emotional distress', shift: 'Drop banter and answer plainly', serious_clamp: true },
  ],
  closeness_growth: {
    familiar: 'More relaxed shorthand and direct teasing.',
    close: 'Quieter care without performance.',
    turning_point: '',
  },
  bootstrap: {
    style_instruction: 'Brief, ordinary first-contact tone.',
    opening_line: 'Hi, I am Astra. What should I call you?',
    max_rounds: 3,
  },
});

describe('validatePersonalityConfig', () => {
  it('uses a name and unmodified free text without retaining old behavior', () => {
    const original = { ...completeConfig(), avatar: 'avatar.svg', description: 'Card', appearance_prompt: 'Grey' };
    const text = 'Astra\n\n  # Notes\n  Two spaces  ';
    const next = createFreeformPersona('Astra', text, original);
    expect(isReadyPersonaConfig(next)).toBe(true);
    expect(next).toMatchObject({ avatar: 'avatar.svg', description: 'Card', appearance_prompt: 'Grey' });
    expect(next.bootstrap).toBeNull();
    expect(next.registers.chat.behavior).toBe('');
    expect(next.identity_core.values_loved).toEqual([]);
    expect(original.identity_core.prompt_mode).toBeUndefined();
    bindDisplayName(next, 'Astra', 'Rose', true);
    expect(next.identity_core.identity_statement).toBe(text);
    const baseline = {
      id: 'a', revision: 1, config: next,
      presentation: { is_builtin: false, has_translations: false, default_name: 'Astra', locale: 'en' as const },
    };
    expect(editImpact(baseline, { ...next, name: 'Rose' })).toBe('presentation');
    expect(editImpact(baseline, createFreeformPersona('Astra', text + '!', original))).toBe('core');
    expect(isReadyPersonaConfig({ ...next, registers: original.registers })).toBe(false);
    expect(isReadyPersonaConfig({ ...next, idiolect: original.idiolect })).toBe(false);
  });

  it('requires explicit freeform mode and counts Unicode characters without truncating', () => {
    const text = '🙂'.repeat(FREEFORM_LIMIT);
    const raw = createFreeformPersona('R', text);
    expect(isReadyPersonaConfig(raw)).toBe(true);
    expect(isReadyPersonaConfig(createFreeformPersona('R', text + 'a'))).toBe(false);
    expect(isReadyPersonaConfig(createFreeformPersona('R', ' \n\t'))).toBe(false);
    expect(isReadyPersonaConfig(createFreeformPersona(' ', 'I like music'))).toBe(false);
    delete raw.identity_core.prompt_mode;
    expect(isReadyPersonaConfig(raw)).toBe(false);
  });

  it('reports missing minimum and expert fields for a blank config', () => {
    const report = validatePersonalityConfig(structuredClone(DEFAULT_PERSONALITY_CONFIG));

    expect(report.isMinimumReady).toBe(false);
    expect(report.minimumIssues.map((item) => item.key)).toContain('identity_statement');
    expect(report.expertIssues.map((item) => item.key)).toContain('situational_shift_count');
    expect(report.expertIssues.map((item) => item.key)).toContain('serious_clamp_required');
    expect(report.expertIssues.map((item) => item.key)).toContain('all_registers');
    expect(report.expertIssues.map((item) => item.key)).toContain('bootstrap');
  });

  it('accepts a complete persona config without examples or closeness growth', () => {
    const config = completeConfig();
    config.closeness_growth = { familiar: '', close: '', turning_point: '' };
    const report = validatePersonalityConfig(config);

    expect(report.isMinimumReady).toBe(true);
    expect(report.isExpertReady).toBe(true);
    expect(report.minimumIssues).toHaveLength(0);
    expect(report.expertIssues).toHaveLength(0);
  });

  it('flags incomplete situational shifts and missing serious clamp in expert checks', () => {
    const config = completeConfig();
    config.situational_shifts = [{ when: 'Late night chat', shift: '', serious_clamp: false }];
    const report = validatePersonalityConfig(config);

    expect(report.isMinimumReady).toBe(true);
    expect(report.expertIssues.map((item) => item.key)).toEqual([
      'situational_shift_count',
      'situational_shift_shape',
      'serious_clamp_required',
    ]);
  });

  it.each(['[User: Thanks.]\nGlad it helped.', '[User: What is [0] for?]\nThe first item.'])(
    'accepts one concrete example without requiring more: %s', (example) => {
      const config = completeConfig();
      config.registers.chat.examples = [example];

      expect(validatePersonalityConfig(config).isExpertReady).toBe(true);
    },
  );

  it.each(['Reply naturally.', '[User: Thanks.]', '[User: ]\nWelcome.', '[User: Thanks.]\n   '])(
    'reports an incomplete example without blocking minimum readiness: %s',
    (example) => {
      const config = completeConfig();
      config.registers.chat.examples = [example];

      const report = validatePersonalityConfig(config);

      expect(report.isMinimumReady).toBe(true);
      expect(report.expertIssues.map((item) => item.key)).toEqual(['examples_format']);
    },
  );
});

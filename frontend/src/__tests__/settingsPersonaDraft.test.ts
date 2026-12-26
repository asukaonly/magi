import { describe, expect, it } from 'vitest';
import {
  applySettingsGeneration, authoredGenerationInput, editSettingsPersona, newSettingsPersonaDraft,
  resetSettingsDescription, settingsPersonaDraftSchema, type SettingsPersonaDraft,
} from '@/components/personality/authoring/settingsPersonaDraft';

function proposal(draft: SettingsPersonaDraft, name: string, voice: string) {
  const config = newSettingsPersonaDraft().config;
  config.name = name;
  config.avatar = 'model.png';
  config.idiolect.sentence_style = voice;
  config.identity_core.identity_statement = 'Enjoys restoring radios';
  config.identity_core.values_loved = ['radios'];
  config.identity_core.values_rejected = ['showing off'];
  config.registers.chat.behavior = 'Notice details';
  config.registers.task.behavior = 'Get started';
  config.registers.chat.examples = ['Generated example'];
  return {
    name, config, description: '', originalDescription: 'Make a tinkerer', authoringLocale: 'en' as const,
    personaId: draft.creation.personaId, revision: draft.creation.revision,
  };
}

describe('settings persona draft ownership', () => {
  it('omits blank forms, tracks hand edits independently and keeps unedited fields generatable', () => {
    let draft = newSettingsPersonaDraft();
    expect(draft.config.name).toBe('');
    expect(authoredGenerationInput(draft)).toBeUndefined();
    const form = structuredClone(draft.config);
    form.name = 'Jules';
    form.avatar = 'my.svg';
    form.identity_core.values_loved = ['long walks'];
    form.registers.chat.examples = ['[User: Hello]\nHi'];
    draft = editSettingsPersona(draft, form, 'en');
    expect(authoredGenerationInput(draft)).toEqual(form);
    const id = draft.creation.personaId;
    draft = applySettingsGeneration(draft, proposal(draft, 'Jules', 'Warm'));
    expect(draft.config).toMatchObject({
      name: 'Jules', avatar: 'my.svg', idiolect: { sentence_style: 'Warm' },
      identity_core: { values_loved: ['long walks'], values_rejected: ['showing off'] },
      registers: { chat: { behavior: 'Notice details', examples: form.registers.chat.examples } },
    });
    expect(authoredGenerationInput(draft)).toEqual(form);
    draft = settingsPersonaDraftSchema.parse(JSON.parse(JSON.stringify(draft)));
    const newer = structuredClone(draft.config);
    newer.registers.chat.examples = [];
    newer.registers.task.behavior = "Check on me first";
    draft = editSettingsPersona(draft, newer, 'zh');
    expect(draft.creation.authoringLocale).toBe('en');
    const sparse = proposal(draft, 'Wrong', 'Quiet');
    delete sparse.config.registers.task;
    draft = applySettingsGeneration(draft, sparse);
    expect(draft.config.registers.task.behavior).toEqual('Check on me first');
    expect(draft.creation.personaId).toBe(id);
    expect(draft.config.name).toBe('Jules');
    expect(draft.config.registers.chat.examples).toEqual([]);
    expect(draft.config.idiolect.sentence_style).toBe('Quiet');
    expect(draft.creation.revision).toBe(3);
  });

  it('clears rejected input without undoing the accepted draft and rejects another identity', () => {
    const draft = newSettingsPersonaDraft();
    const accepted = applySettingsGeneration(draft, proposal(draft, 'Ally', 'Warm'));
    accepted.creation.description = 'Do it differently';
    const reset = resetSettingsDescription(accepted);
    expect(reset.creation.description).toBe('');
    expect(reset.config.name).toBe('Ally');
    expect(reset.origin?.originalDescription).toBe('Make a tinkerer');
    expect(() => applySettingsGeneration(reset, proposal(draft, 'Old', 'Voice'))).toThrow('revision');
    expect(() => applySettingsGeneration(reset, proposal(newSettingsPersonaDraft(), 'Other', 'Voice'))).toThrow('revision');
  });
});

import { DEFAULT_PERSONALITY_CONFIG, type PersonalityConfig } from '@/api/modules/personas';

export { FREEFORM_LIMIT, isFreeform } from '@/utils/personaValidation';

/** Carry over card metadata only. The supplied text owns the entire persona voice. */
export function createFreeformPersona(
  name: string, text: string, source?: PersonalityConfig,
): PersonalityConfig {
  const config = structuredClone(DEFAULT_PERSONALITY_CONFIG);
  config.name = name;
  config.identity_core.prompt_mode = 'freeform';
  config.identity_core.identity_statement = text;
  if (source) {
    config.avatar = source.avatar;
    config.description = source.description;
    config.appearance_prompt = source.appearance_prompt;
  }
  return config;
}

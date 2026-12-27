import { z } from 'zod';

// ---------------------------------------------------------------------------
// Personality config types (schema of a persona's `config` field)
// ---------------------------------------------------------------------------

const identityCoreSchema = z.object({
  prompt_mode: z.literal('freeform').optional(),
  identity_statement: z.string(),
  values_loved: z.array(z.string()),
  values_rejected: z.array(z.string()),
  attention_biases: z.array(z.string()),
});

const idiolectSchema = z.object({
  sentence_style: z.string(),
  vocab_available: z.array(z.string()),
  vocab_avoided: z.array(z.string()),
  structural_quirks: z.array(z.string()),
  chattiness: z.number().min(0).max(1).optional(),
});

const registerSchema = z.object({
  description: z.string(),
  behavior: z.string(),
  examples: z.array(z.string()),
});

const shiftSchema = z.object({
  when: z.string(),
  shift: z.string(),
  serious_clamp: z.boolean(),
});

const growthSchema = z.object({
  familiar: z.string(),
  close: z.string(),
  turning_point: z.string(),
});

const bootstrapSchema = z.object({
  style_instruction: z.string(),
  opening_line: z.string(),
  max_rounds: z.number(),
  opening_examples: z.array(z.string()).optional(),
});

export const personalityConfigSchema = z.object({
  name: z.string(),
  avatar: z.string(),
  description: z.string(),
  appearance_prompt: z.string(),
  identity_core: identityCoreSchema,
  idiolect: idiolectSchema,
  registers: z.record(z.string(), registerSchema),
  situational_shifts: z.array(shiftSchema),
  closeness_growth: growthSchema,
  interim_lines: z.record(z.string(), z.array(z.string())),
  bootstrap: bootstrapSchema.nullable(),
}).refine((config) => {
  if (config.identity_core.prompt_mode !== 'freeform') return true;
  // Do not restore a text editor with hidden structured instructions.
  const { identity_core: core, idiolect: voice } = config;
  return !core.values_loved.length && !core.values_rejected.length && !core.attention_biases.length &&
    !voice.sentence_style && !voice.vocab_available.length && !voice.vocab_avoided.length &&
    !voice.structural_quirks.length && (voice.chattiness ?? 0.5) === 0.5 &&
    Object.entries(config.registers).every(([name, r]) =>
      ['chat', 'analysis', 'task', 'emotional', 'crisis'].includes(name) &&
      !r.behavior && !r.description && !r.examples.length) &&
    !config.situational_shifts.length && !Object.values(config.closeness_growth).some(Boolean) &&
    !Object.keys(config.interim_lines).length && config.bootstrap === null;
});

export type IdentityCore = z.infer<typeof identityCoreSchema>;
export type Idiolect = z.infer<typeof idiolectSchema>;
export type PersonaRegister = z.infer<typeof registerSchema>;
export type SituationalShift = z.infer<typeof shiftSchema>;
export type ClosenessGrowth = z.infer<typeof growthSchema>;
export type BootstrapConfig = z.infer<typeof bootstrapSchema>;
export type PersonalityConfig = z.infer<typeof personalityConfigSchema>;

// ---------------------------------------------------------------------------
// Personality config defaults
// ---------------------------------------------------------------------------

export const DEFAULT_IDENTITY_CORE: IdentityCore = {
  identity_statement: '',
  values_loved: [],
  values_rejected: [],
  attention_biases: [],
};

export const DEFAULT_IDIOLECT: Idiolect = {
  sentence_style: '',
  vocab_available: [],
  vocab_avoided: [],
  structural_quirks: [],
  chattiness: 0.5,
};

export const DEFAULT_CLOSENESS_GROWTH: ClosenessGrowth = {
  familiar: '',
  close: '',
  turning_point: '',
};

export const DEFAULT_PERSONALITY_CONFIG: PersonalityConfig = {
  name: 'AI Assistant',
  avatar: '',
  description: '',
  appearance_prompt: '',
  identity_core: DEFAULT_IDENTITY_CORE,
  idiolect: DEFAULT_IDIOLECT,
  registers: {
    chat: { description: '', behavior: '', examples: [] },
    analysis: { description: '', behavior: '', examples: [] },
    task: { description: '', behavior: '', examples: [] },
    emotional: { description: '', behavior: '', examples: [] },
    crisis: { description: '', behavior: '', examples: [] },
  },
  situational_shifts: [],
  closeness_growth: DEFAULT_CLOSENESS_GROWTH,
  interim_lines: {},
  bootstrap: null,
};

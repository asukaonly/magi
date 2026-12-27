import { personalityConfigSchema, type PersonalityConfig, type PersonaRegister, type SituationalShift } from '@/api/modules/personas';

export type PersonaValidationScope = 'minimum' | 'expert';

export interface PersonaValidationIssue {
  key: string;
  labelKey: string;
  scope: PersonaValidationScope;
}

export interface PersonaValidationReport {
  minimumIssues: PersonaValidationIssue[];
  expertIssues: PersonaValidationIssue[];
  isMinimumReady: boolean;
  isExpertReady: boolean;
}

export const REQUIRED_PERSONA_REGISTERS = ['chat', 'analysis', 'task', 'emotional', 'crisis'] as const;
export const FREEFORM_LIMIT = 12_000;
export const isFreeform = (config: PersonalityConfig) => config.identity_core.prompt_mode === 'freeform';

const hasText = (value: unknown): boolean => typeof value === 'string' && value.trim().length > 0;

const nonEmptyCount = (items: unknown[] | undefined): number =>
  Array.isArray(items) ? items.filter((item) => hasText(item)).length : 0;

const isCompleteSituationalShift = (item: Partial<SituationalShift> | undefined): boolean =>
  Boolean(item && hasText(item.when) && hasText(item.shift));

const isCompleteRegister = (item: Partial<PersonaRegister> | undefined): boolean =>
  Boolean(item && hasText(item.description) && hasText(item.behavior));

const issue = (key: string, labelKey: string, scope: PersonaValidationScope): PersonaValidationIssue => ({
  key,
  labelKey,
  scope,
});

export const validatePersonalityConfig = (config: PersonalityConfig): PersonaValidationReport => {
  const minimumIssues: PersonaValidationIssue[] = [];
  const expertIssues: PersonaValidationIssue[] = [];

  if (!hasText(config.name)) minimumIssues.push(issue('name', 'personality.fields.name', 'minimum'));
  if (isFreeform(config)) {
    const text = config.identity_core.identity_statement;
    if (!hasText(text)) {
      minimumIssues.push(issue('identity_statement', 'personality.fields.freeformPrompt', 'minimum'));
    } else if (Array.from(text).length > FREEFORM_LIMIT) {
      minimumIssues.push(issue('freeform_length', 'personality.validationIssues.freeformLength', 'minimum'));
    }
    const ready = minimumIssues.length === 0;
    return { minimumIssues, expertIssues, isMinimumReady: ready, isExpertReady: ready };
  }
  if (!hasText(config.identity_core.identity_statement)) {
    minimumIssues.push(issue('identity_statement', 'personality.fields.identityStatement', 'minimum'));
  }
  if (nonEmptyCount(config.identity_core.values_loved) === 0) {
    minimumIssues.push(issue('values_loved', 'personality.fields.valuesLoved', 'minimum'));
  }
  if (nonEmptyCount(config.identity_core.values_rejected) === 0) {
    minimumIssues.push(issue('values_rejected', 'personality.fields.valuesRejected', 'minimum'));
  }
  if (!hasText(config.idiolect.sentence_style)) {
    minimumIssues.push(issue('sentence_style', 'personality.fields.sentenceStyle', 'minimum'));
  }
  if (!hasText(config.registers.chat?.behavior)) {
    minimumIssues.push(issue('chat_register', 'personality.registers.chat', 'minimum'));
  }

  const shifts = Array.isArray(config.situational_shifts) ? config.situational_shifts : [];
  const completeShifts = shifts.filter(isCompleteSituationalShift);
  if (completeShifts.length < 1) {
    expertIssues.push(issue('situational_shift_count', 'personality.validationIssues.situationalShiftCount', 'expert'));
  }
  if (shifts.some((item) => !isCompleteSituationalShift(item))) {
    expertIssues.push(issue('situational_shift_shape', 'personality.validationIssues.situationalShiftShape', 'expert'));
  }
  if (!completeShifts.some((item) => Boolean(item.serious_clamp))) {
    expertIssues.push(issue('serious_clamp_required', 'personality.validationIssues.seriousClampRequired', 'expert'));
  }

  const missingRegisters = REQUIRED_PERSONA_REGISTERS.filter((key) => !isCompleteRegister(config.registers[key]));
  if (missingRegisters.length > 0) {
    expertIssues.push(issue('all_registers', 'personality.validationIssues.allRegisters', 'expert'));
  }

  const hasMalformedExample = Object.values(config.registers).some((register) =>
    register.examples.some((example) => hasText(example) && !/^\s*\[User:\s*\S[\s\S]*?\]\s*\n\s*\S/.test(example)),
  );
  if (hasMalformedExample) {
    expertIssues.push(issue('examples_format', 'personality.validationIssues.examplesFormat', 'expert'));
  }

  if (!config.bootstrap || !hasText(config.bootstrap.style_instruction) || !hasText(config.bootstrap.opening_line)) {
    expertIssues.push(issue('bootstrap', 'personality.validationIssues.bootstrap', 'expert'));
  }

  return {
    minimumIssues,
    expertIssues,
    isMinimumReady: minimumIssues.length === 0,
    isExpertReady: minimumIssues.length === 0 && expertIssues.length === 0,
  };
};

export function isReadyPersonaConfig(value: unknown): value is PersonalityConfig {
  const parsed = personalityConfigSchema.safeParse(value);
  return parsed.success && validatePersonalityConfig(parsed.data).isMinimumReady;
}

export const formatPersonaValidationIssues = (
  issues: PersonaValidationIssue[],
  t: (key: string, options?: Record<string, unknown>) => string,
): string[] => issues.map((item) => t(item.labelKey));

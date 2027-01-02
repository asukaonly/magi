import { z } from 'zod';
import type { ReasoningEffort } from '@/api/modules/config';

export type ReasoningPreference = 'auto' | 'fast' | 'deep';
export type ReasoningChoice = ReasoningPreference | ReasoningEffort;

export const effortSchema = z.enum([
  'off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max',
] as const satisfies readonly ReasoningEffort[]);

export const fixedReasoningSchema = z.object({
  model_key: z.string().regex(/^[a-f0-9]{64}$/),
  effort: effortSchema,
}).strict();
export type FixedReasoning = z.infer<typeof fixedReasoningSchema>;

export function reasoningDraftSignature(choice: FixedReasoning | null, draft: string): string {
  return choice ? JSON.stringify(['fixed_reasoning', choice.model_key, choice.effort, draft]) : draft;
}

/** Verify the binding before restoring a retry and return its inner draft signature. */
export function unwrapReasoningDraft(choice: FixedReasoning | undefined, signature: string): string | null {
  if (!signature.startsWith('["fixed_reasoning",')) return choice ? null : signature;
  if (!choice) return null;
  try {
    const parsed: unknown = JSON.parse(signature);
    return Array.isArray(parsed) && typeof parsed[3] === 'string'
      && reasoningDraftSignature(choice, parsed[3]) === signature ? parsed[3] : null;
  } catch {
    return null;
  }
}

export type ParsedReasoningMessage = {
  message: string;
  preference: ReasoningPreference;
  explicit: boolean;
};

export type ReasoningModifierDecoration = {
  leadingText: string;
  modifierText: string;
  trailingText: string;
};

const REASONING_MODIFIER_PATTERN = /^(\s*)(\/(auto|fast|deep))(?=$|\s)([ \t]*)/i;

export const getReasoningModifierDecoration = (
  input: string,
): ReasoningModifierDecoration | null => {
  const match = input.match(REASONING_MODIFIER_PATTERN);
  if (!match) return null;

  const leadingText = match[1];
  const modifierText = match[2];
  return {
    leadingText,
    modifierText,
    trailingText: input.slice(leadingText.length + modifierText.length),
  };
};

export const parseReasoningMessage = (input: string): ParsedReasoningMessage => {
  const match = input.match(REASONING_MODIFIER_PATTERN);
  if (!match) {
    return {
      message: input,
      preference: 'auto',
      explicit: false,
    };
  }
  return {
    message: input.slice(match[0].length),
    preference: match[3].toLowerCase() as ReasoningPreference,
    explicit: true,
  };
};

export const readReasoningPreference = (
  payload: Record<string, unknown> | null | undefined,
): ReasoningPreference | null => {
  const value = payload?.reasoning_preference;
  return value === 'auto' || value === 'fast' || value === 'deep'
    ? value
    : null;
};

export const applyReasoningModifier = (
  input: string,
  preference: ReasoningPreference,
): string => {
  const message = parseReasoningMessage(input).message.trimStart();
  if (preference === 'auto') {
    return message;
  }
  return `/${preference}${message ? ` ${message}` : ' '}`;
};

import type { TrialAnswer, PreviewTurn } from '@/api/modules/chatPreview';
import type { LanguageCode } from '@/api/modules/config';
import { personasApi, type PersonaReferenceIdentity, type PersonalityConfig } from '@/api/modules/personas';
import { isReadyPersonaConfig } from '@/utils/personaValidation';
import { adjustmentSample } from '../authoring/adjustmentSample';
import { editSettingsPersona, type SettingsPersonaDraft } from '../authoring/settingsPersonaDraft';
import type { DraftCheckpoint } from '../authoring/useDraftUndo';
import { answerContent } from './trialModel';

export type TuningScope = 'auto' | 'voice' | 'expression';
export interface TuningRequest { instruction: string; scope: TuningScope }
export interface TuningChange { label: string; before: string; after: string }
export interface TuningProposal { draft: DraftCheckpoint; changes: TuningChange[]; answer: TrialAnswer }

const voiceFields = {
  sentence_style: 'sentenceStyle', vocab_available: 'vocabAvailable',
  vocab_avoided: 'vocabAvoided', structural_quirks: 'structuralQuirks',
};
function visible(value: string | string[]) {
  return Array.isArray(value) ? value.join('\n') : value;
}

/** Build exactly the proposal shown to the user. Never assign a returned whole persona. */
export async function suggestAdjustment(options: {
  tuning: TuningRequest;
  locale: LanguageCode;
  current: PersonalityConfig;
  creation?: SettingsPersonaDraft;
  publicReference?: PersonaReferenceIdentity;
  history: PreviewTurn[];
  question: string;
  answer: TrialAnswer;
  includeSample: boolean;
  signal: AbortSignal;
}): Promise<Omit<TuningProposal, 'answer'>> {
  const { tuning, current, locale, creation, question, answer, history } = options;
  const register = answer.receipt.active_register;
  const response = await personasApi.adjust({
    current_config: current, ...tuning, target_language: locale === 'zh' ? 'Chinese' : 'English',
    intent: creation?.origin?.intent,
    ...(!creation && options.publicReference?.source_kind === 'public_person_reference'
      ? { public_reference: options.publicReference } : {}),
    target: {
      active_register: register,
      sample: options.includeSample ? adjustmentSample(history, question, answerContent(answer)) : undefined,
    },
  }, options.signal);
  const result = response.data;
  if (!response.success || !isReadyPersonaConfig(result)) throw new Error('Invalid trial adjustment');
  const config = structuredClone(current);
  const changes: TuningChange[] = [];
  const acceptVoice = <K extends keyof typeof voiceFields>(key: K) => {
    const before = visible(current.idiolect[key]);
    const after = visible(result.idiolect[key]);
    if (before === after) return;
    config.idiolect[key] = result.idiolect[key];
    changes.push({ label: voiceFields[key], before, after });
  };
  if (tuning.scope !== 'expression') {
    acceptVoice('sentence_style');
    acceptVoice('vocab_available');
    acceptVoice('vocab_avoided');
    acceptVoice('structural_quirks');
  }
  if (tuning.scope !== 'voice' && config.registers[register] && result.registers[register]) {
    const before = current.registers[register].behavior;
    const after = result.registers[register].behavior;
    if (before !== after) {
      config.registers[register].behavior = after;
      changes.push({ label: 'registerBehavior', before, after });
    }
  }
  if (!changes.length || !isReadyPersonaConfig(config)) throw new Error('Empty trial adjustment');
  const authoredFields = creation && editSettingsPersona(creation, config, locale).authoredFields;
  return { draft: { config, authoredFields }, changes };
}

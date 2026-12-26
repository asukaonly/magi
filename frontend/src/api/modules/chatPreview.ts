/**
 * Timed preview client for POST /api/chat/preview.
 *
 * The desktop gateway buffers proxied HTTP responses, so the server returns
 * validated bubbles together with their intended reveal delays. This client
 * applies those delays locally and yields bubbles one at a time.
 */

import { z } from 'zod';
import { authenticatedFetch, resolveApiBaseUrl } from '../client';
import { isRecord } from '../../utils/value-guards';
import type { CommunicationLanguage, LanguageCode, LLMConfig } from './config';
import type { PersonalityConfig } from './personas';

export interface PreviewTurn {
  role: 'user' | 'assistant';
  content: string;
}

/** Complete inline persona config for an unsaved onboarding draft. */
export type PreviewPersonaOverride = PersonalityConfig;

export interface ChatPreviewRequest {
  /** A known persona seed. Omit when sending `persona_override` instead. */
  seed_slug?: string;
  /** The preview uses the unsaved display locale and reply preference. */
  locale?: LanguageCode;
  communication_language?: CommunicationLanguage;
  history: PreviewTurn[];
  message: PreviewTurn;
  /**
   * Optional unsaved LLM configuration. During onboarding the user has not yet
   * persisted their provider/model selections, so we pass the in-progress
   * config here and the backend resolves a throwaway core adapter from it
   * (falling back to the persisted config when omitted).
   */
  llm_override?: LLMConfig;
  /**
   * Optional complete inline persona config. Used to preview an onboarding-generated
   * (unsaved) persona; exactly one of `seed_slug` / `persona_override` must be
   * provided.
   */
  persona_override?: PreviewPersonaOverride;
}

const equalityKey = z.string().regex(/^[0-9a-f]{64}$/);
const trialReceiptSchema = z.object({
  context_key: equalityKey,
  input_key: equalityKey,
  active_register: z.enum(['chat', 'casual', 'analysis', 'task', 'emotional', 'crisis']),
  stage: z.enum(['initial', 'familiar', 'close']),
  unchanged: z.boolean(),
  history_key: equalityKey.optional(),
});

export type TrialReceipt = z.infer<typeof trialReceiptSchema>;
export type TrialCategory = 'chat' | 'analysis' | 'task';
export type TrialSource = { mode: TrialReceipt['stage'] } | {
  mode: 'current';
  persona_id: string;
  expected_updated_at: number;
  presentation_locale: LanguageCode;
  history_key?: string;
};
export type TrialMode = TrialSource['mode'];

export interface EditorTrialRequest {
  persona_override: PersonalityConfig;
  history: PreviewTurn[];
  message: { role: 'user'; content: string };
  trial: TrialSource & {
    category: TrialCategory;
    compare_with?: Pick<TrialReceipt, 'context_key' | 'input_key'>;
    resample?: boolean;
  };
}

export interface TrialAnswer {
  bubbles: string[];
  reaction?: string;
  receipt: TrialReceipt;
}

export class TrialContextChanged extends Error {}
export class TrialRelationshipUnavailable extends Error {}

interface PreviewDeliverySegment {
  content: string;
  delay_ms: number;
}

function isPreviewSegment(value: unknown): value is PreviewDeliverySegment {
  return isRecord(value)
    && typeof value.content === 'string' && value.content.trim().length > 0
    && typeof value.delay_ms === 'number' && Number.isInteger(value.delay_ms)
    && value.delay_ms >= 0 && value.delay_ms <= 10_000;
}

function waitForPreviewDelay(delayMs: number): Promise<void> {
  if (delayMs <= 0) return Promise.resolve();
  return new Promise((resolve) => globalThis.setTimeout(resolve, delayMs));
}

async function requestPreview(request: ChatPreviewRequest | EditorTrialRequest, signal?: AbortSignal) {
  const baseUrl = resolveApiBaseUrl();
  const response = await authenticatedFetch(`${baseUrl}/chat/preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok) {
    if ('trial' in request) {
      if (response.status === 409) throw new TrialContextChanged('Trial context changed');
      if (request.trial.mode === 'current' && [401, 403, 503].includes(response.status)) {
        throw new TrialRelationshipUnavailable('Relationship preview unavailable');
      }
      throw new Error(`Editor trial failed (${response.status})`);
    }
    const detail = await response.text();
    throw new Error(`chat preview failed (${response.status}): ${detail}`);
  }

  const payload: unknown = await response.json();
  if (!isRecord(payload) || !Array.isArray(payload.segments) || !payload.segments.every(isPreviewSegment)) {
    throw new Error('Invalid chat preview segments.');
  }
  if (payload.reaction_emoji !== undefined) {
    if (typeof payload.reaction_emoji !== 'string' || !payload.reaction_emoji.trim() || payload.segments.length) {
      throw new Error('Invalid chat preview reaction.');
    }
  }
  return { segments: payload.segments, reaction: payload.reaction_emoji, trial: payload.trial };
}

export async function previewDraft(request: EditorTrialRequest, signal: AbortSignal): Promise<TrialAnswer> {
  const payload = await requestPreview(request, signal);
  const receipt = trialReceiptSchema.parse(payload.trial);
  const prior = request.trial.compare_with;
  const current = request.trial.mode === 'current';
  if ((prior && receipt.context_key !== prior.context_key)
      || (!current && receipt.stage !== request.trial.mode)
      || Boolean(receipt.history_key) !== (current && !receipt.unchanged)
      || (receipt.unchanged && (!prior || receipt.input_key !== prior.input_key
          || request.trial.resample || payload.reaction || payload.segments.length))) {
    throw new Error('Mismatched editor trial receipt');
  }
  return { bubbles: payload.segments.map(segment => segment.content), reaction: payload.reaction, receipt };
}

export async function* streamChatPreview(
  request: ChatPreviewRequest,
  init?: { signal?: AbortSignal },
): AsyncGenerator<string | { reactionEmoji: string }, void, unknown> {
  const payload = await requestPreview(request, init?.signal);
  if (payload.reaction) {
    yield { reactionEmoji: payload.reaction };
    return;
  }

  for (const [index, segment] of payload.segments.entries()) {
    await waitForPreviewDelay(segment.delay_ms);
    const prefix = index === 0 ? '' : '‖';
    yield `${prefix}${segment.content}`;
  }
}

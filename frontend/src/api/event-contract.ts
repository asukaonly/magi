import { z } from 'zod';
import { DEFAULT_USER_ID } from '@/constants/app';
import {
  validateProductContextUsage, validateProductMessageHidden, validateProductMessageUpsert,
  validateProductResponseDisplay, validateProductResponsePreview, validateProductTurnControl,
  validateProductTurnPresentation,
} from './generated/product-events-validators';
import type { components as ProductEvents } from './generated/product-events-types';
import { executionTraceSummarySchema } from './trace-contract';
import { ApiContractError } from './config-contract';
import type { ChatHistoryMessage, ChatSessionListItem, ChatAttachment, ConversationHistory, SessionListResponse } from './modules/messages';
import type { BackgroundTaskDTO } from './modules/backgroundTasks';
import {
  validateChatDisplayMessage, validateChatSessionSummary,
  validateBackgroundTaskView, validateRunEvent, validateHistoryPageResponse, validateSessionPageResponse,
} from './generated/events-validators';

const record = z.record(z.string(), z.unknown());
const text = z.string().trim().min(1);
const identity = z.string().regex(/\S/);
const nullableText = z.string().nullable().optional();
export const attachmentSchema = z.object({
  attachment_id: text, kind: text, original_name: z.string(),
  mime_type: z.string().optional(), size_bytes: z.number().finite().nonnegative().optional(),
  storage_path: z.string().optional(), sha256: z.string().optional(),
  parse_status: z.string().optional(), derived_text_excerpt: z.string().optional(), derived_text_path: z.string().optional(),
}).passthrough();

const historyFields = z.object({
  message_id: nullableText, message_kind: nullableText, persona_id: nullableText,
  role: z.enum(['user', 'assistant']), content: z.string(), timestamp: z.number().finite(),
  turn_id: nullableText, kind: z.enum(['user', 'assistant', 'status']).nullish(),
  trace_display_mode: nullableText, allow_trace_collapse: z.boolean().optional(),
  trace_summary: executionTraceSummarySchema.nullish(), trace_available: z.boolean().optional(),
  attachments: z.array(attachmentSchema),
  run_state: z.object({
    state: text, run_id: nullableText, run_revision: z.number().int().optional(),
    run_disposition: nullableText, can_cancel: z.boolean().optional(), can_detach: z.boolean().optional(),
    error_text: nullableText, completed_at_ms: z.number().finite().nullish(),
  }).nullish(),
  reply_to: z.object({ message_id: text, role: z.enum(['user', 'assistant']), message_kind: nullableText, content_excerpt: z.string() }).nullish(),
  label: z.object({ kind: text, text: z.string(), applied_by: text, source: text, created_at_ms: z.number().finite() }).nullish(),
  payload: record.nullish(),
});

function readChatMessageFields(value: unknown): ChatHistoryMessage | null {
  const parsed = historyFields.safeParse(value);
  if (!parsed.success || (parsed.data.trace_summary && parsed.data.trace_summary.turn_id !== parsed.data.turn_id)) {
    return null;
  }
  const row = parsed.data;
  if (row.turn_id != null && !row.turn_id.trim()) return null;
  if ((row.message_kind === 'assistant_final' || row.message_kind === 'assistant_rhythm_segment')
      && (row.role !== 'assistant' || !row.message_id?.trim())) return null;
  return parsed.data;
}

export function parseChatMessage(value: unknown): ChatHistoryMessage {
  const parsed = validateChatDisplayMessage(value) && readChatMessageFields(value);
  if (!parsed) throw new ApiContractError('Invalid chat message response');
  return parsed;
}

export function parseChatSession(value: unknown): ChatSessionListItem {
  if (!validateChatSessionSummary(value)) throw new ApiContractError('Invalid chat session response');
  return value;
}

export function parseBackgroundTask(value: unknown): BackgroundTaskDTO {
  if (!validateBackgroundTaskView(value)) throw new ApiContractError('Invalid background task response');
  return value;
}

export function parseAttachments(value: unknown): ChatAttachment[] {
  const parsed = z.array(attachmentSchema).safeParse(value);
  if (!parsed.success) throw new ApiContractError('Invalid chat attachments');
  return parsed.data;
}

export { validateRunEvent };
export const delegationStateSchema = z.enum(['started', 'running', 'finished', 'failed', 'cancelled', 'discarded', 'applied']);
type Events = ProductEvents['schemas'];
export type ExecutionControlPayload = Events['ProductTurnControl'];

function currentTurn(data: { user_id: string; session_id: string; turn_id: string }) {
  return data.user_id === DEFAULT_USER_ID && Boolean(data.session_id.trim() && data.turn_id.trim());
}

function currentChange(data: Events['ProductMessageHidden']) {
  return data.user_id === DEFAULT_USER_ID
    && (data.session_summary == null || data.session_summary.session_id === data.session_id);
}

export function isCurrentTurnControl(data: unknown): data is ExecutionControlPayload {
  return validateProductTurnControl(data) && currentTurn(data) && Boolean(data.state.trim());
}

export function readCurrentUpsert(data: unknown) {
  if (!validateProductMessageUpsert(data) || !currentChange(data) || data.message.message_id !== data.message_id) return null;
  const message = readChatMessageFields(data.message);
  return message && { ...data, message };
}

export function isCurrentHide(data: unknown): data is Events['ProductMessageHidden'] {
  return validateProductMessageHidden(data) && currentChange(data);
}

const responsePlan = z.object({
  assistant_surface_mode: z.literal('final_only').optional(),
  trace_display_mode: nullableText,
  allow_trace_collapse: z.boolean().optional(),
}).nullish();

export function readCurrentResponse(data: unknown) {
  if (!validateProductResponseDisplay(data) || !currentTurn(data)) return null;
  const plan = responsePlan.safeParse(data.ux_plan);
  if (!plan.success) return null;
  const attachments = z.array(attachmentSchema).safeParse(data.attachments ?? []);
  return attachments.success ? { ...data, ux_plan: plan.data, attachments: attachments.data } : null;
}

export function isCurrentPreview(data: unknown): data is Events['ProductResponsePreview'] {
  return validateProductResponsePreview(data) && currentTurn(data)
    && Number.isSafeInteger(data.seq)
    && data.is_final === (data.event.kind === 'done')
    && ((data.event.kind !== 'text_delta' && data.event.kind !== 'status_update') || Boolean(data.event.text));
}

export function isCurrentPresentation(data: unknown): data is Events['ProductTurnPresentation'] {
  return validateProductTurnPresentation(data) && currentTurn(data);
}

const contextUsageSchema = z.object({
  session_id: identity, turn_id: identity,
  used_tokens: z.number().finite().nonnegative(), window_size: z.number().finite().nonnegative(),
  input_capacity: z.number().int().nonnegative(), threshold: z.number().finite().nonnegative(),
  measurement: z.enum(['actual', 'estimated']), model_provider: nullableText, model_id: nullableText,
  updated_at_ms: z.number().finite().nullish(), timestamp: z.number().finite().optional(),
});

export function readCurrentContextUsage(data: unknown) {
  if (!validateProductContextUsage(data) || !currentTurn(data)) return null;
  const parsed = contextUsageSchema.safeParse(data);
  return parsed.success ? parsed.data : null;
}

const sessionSchema = z.unknown().transform(parseChatSession);
const historyMessageSchema = z.unknown().transform(parseChatMessage);
const historyContextUsageSchema = contextUsageSchema.extend({
  user_id: identity, updated_at_ms: z.number().finite(),
});
const pageFields = {
  revision: text,
  not_modified: z.boolean(),
  has_more: z.boolean(),
  next_before: text.nullable(),
};
function validPageMetadata(page: { not_modified: boolean; has_more: boolean; next_before: string | null; count: number }): boolean {
  return page.has_more === Boolean(page.next_before) && (!page.not_modified || (page.count === 0 && !page.has_more));
}
export function parseSessionList(value: unknown): SessionListResponse {
  if (!validateSessionPageResponse(value)) throw new ApiContractError('Invalid session page response');
  const parsed = z.object({ ...pageFields, user_id: identity, sessions: z.array(sessionSchema), count: z.number().int().nonnegative() }).safeParse(value);
  if (!parsed.success || !validPageMetadata(parsed.data) || parsed.data.count !== parsed.data.sessions.length) throw new ApiContractError('Invalid session list response');
  return parsed.data;
}
export function parseConversationHistory(value: unknown): ConversationHistory {
  if (!validateHistoryPageResponse(value)) throw new ApiContractError('Invalid history page response');
  const parsed = z.object({
    ...pageFields,
    user_id: identity, session_id: identity, messages: z.array(historyMessageSchema), count: z.number().int().nonnegative(),
    history_version: z.number().int().nonnegative(), context_usage: historyContextUsageSchema.nullable(),
  }).safeParse(value);
  if (!parsed.success || !validPageMetadata(parsed.data) || parsed.data.count !== parsed.data.messages.length) throw new ApiContractError('Invalid conversation history response');
  const usage = parsed.data.context_usage;
  if (usage && (usage.user_id !== parsed.data.user_id || usage.session_id !== parsed.data.session_id)) {
    throw new ApiContractError('History context usage identity mismatch');
  }
  return parsed.data;
}

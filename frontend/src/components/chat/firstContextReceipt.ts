import { z } from 'zod';
import { memoryApi } from '@/api/modules/memory';
import { memoryPortraitSelfApi } from '@/api/modules/memoryPortraitSelf';
import { profileApi } from '@/api/modules/profile';
import { DEFAULT_USER_ID } from '@/constants';
import type { FirstContextQuestionId } from '@/domain/chat/first-context';

export interface AnswerRef {
  sessionId: string;
  messageId: string;
  questionId: FirstContextQuestionId;
}

const itemSchema = z.object({
  id: z.string().min(1), text: z.string().trim().min(1), source: z.string(),
  assertion_id: z.string().nullable(), updated_at: z.number().nullable().optional(),
  display_status: z.enum(['complete', 'partial', 'unavailable']).optional(),
  evidence_basis: z.enum(['direct_report', 'user_confirmed', 'inferred', 'unknown']).optional(),
  basis_refs: z.array(z.string()),
  correction_value: z.string().nullish(),
  correction_trait_name: z.string().nullish(),
});
const itemsSchema = z.object({ items: z.array(itemSchema) });
const portraitSchema = z.object({
  is_stale: z.boolean(),
  self_view: z.object({ world: z.object({ groups: z.array(itemsSchema) }), recent: itemsSchema, review: itemsSchema }),
});
const eventsSchema = z.object({ items: z.array(z.object({
  event_id: z.string().min(1), source_item_id: z.string().nullable(), source: z.string(),
  author_type: z.string().nullable(), session_id: z.string().nullable(), user_id: z.string().nullable(),
  cognition_eligible: z.boolean(), deleted_at: z.number().nullish(),
})) });
type Item = z.infer<typeof itemSchema>;
export type NameSuggestion = { assertionId: string; name: string };
export type Receipt = {
  items: (Item & { recent: boolean })[];
  suggestion?: NameSuggestion;
  canSetName: boolean;
};

const addressTrait = 'communication.address.preferred';

export async function readFirstContextReceipt(
  { sessionId, messageId, questionId }: AnswerRef,
  editedAssertionId?: string,
): Promise<Receipt> {
  const [rawPortrait, source] = await Promise.all([
    memoryPortraitSelfApi.get(DEFAULT_USER_ID),
    memoryApi.getL1Events({ source: 'chat', source_item_id: messageId, session_id: sessionId, user_id: DEFAULT_USER_ID, limit: 1 }),
  ]);
  const portrait = portraitSchema.parse(rawPortrait);
  const event = eventsSchema.parse(source).items.find((row) =>
    row.source === 'chat' && row.author_type === 'user' && row.user_id === DEFAULT_USER_ID
    && row.session_id === sessionId && row.source_item_id === messageId && row.deleted_at == null);
  if (!event || portrait.is_stale) return { items: [], canSetName: false };

  const supported = (item: Item) => item.display_status === 'complete'
    && (item.evidence_basis === 'direct_report' || item.evidence_basis === 'user_confirmed')
    && item.basis_refs.includes(`event:${event.event_id}`);
  const view = portrait.self_view;
  const world = view.world.groups.flatMap((group) => group.items);
  const seen = new Set<string>();
  const items = [
    ...world.map((item) => ({ ...item, recent: false })),
    ...view.recent.items.map((item) => ({ ...item, recent: true })),
  ].filter((item) => {
    const ownEdit = editedAssertionId && item.assertion_id === editedAssertionId
      && item.correction_trait_name === addressTrait && item.evidence_basis === 'user_confirmed'
      && item.display_status === 'complete' && !item.recent;
    if (seen.has(item.id) || (!ownEdit && !supported(item))) return false;
    seen.add(item.id);
    return true;
  }).slice(0, 2);

  // Only this question admits a suggestion. Review items are never saved receipts.
  const canSetName = questionId === 'preferred_name' && event.cognition_eligible
    && !world.some((item) => item.correction_trait_name === addressTrait || item.basis_refs.includes('profile:preferred_form_of_address'));
  if (!canSetName) return { items, canSetName };
  const candidates = view.review.items.filter((item) =>
    supported(item) && item.correction_trait_name === addressTrait && item.basis_refs.includes('status:tentative'));
  const candidate = candidates.length === 1 ? candidates[0] : null;
  const name = candidate?.correction_value?.trim();
  const suggestion = name && candidate?.assertion_id ? { assertionId: candidate.assertion_id, name } : undefined;
  return { items, suggestion, canSetName };
}

const savedProfile = z.object({
  user_id: z.literal(DEFAULT_USER_ID),
  preferred_form_of_address: z.string(),
  field_sources: z.object({ preferred_form_of_address: z.object({ assertion_id: z.string().min(1) }) }),
});

export async function savePreferredName(name: string, suggestion?: NameSuggestion): Promise<string> {
  const confirming = suggestion && name === suggestion.name;
  if (confirming) {
    const result = await memoryApi.submitAssertionFeedback(suggestion.assertionId, 'confirmed');
    if (result.assertion_id !== suggestion.assertionId || result.trait_value !== name) {
      throw new Error('Unexpected name confirmation receipt');
    }
  }
  const profile = savedProfile.parse(confirming
    ? await profileApi.getMe()
    : await profileApi.updateMe({ preferred_form_of_address: name }));
  const id = profile.field_sources.preferred_form_of_address.assertion_id;
  if (profile.preferred_form_of_address !== name || (confirming && id !== suggestion.assertionId)) {
    throw new Error('Preferred name did not match the saved field');
  }
  return id;
}

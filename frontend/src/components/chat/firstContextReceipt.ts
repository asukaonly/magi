import { z } from 'zod';
import { memoryApi } from '@/api/modules/memory';
import { memoryPortraitSelfApi } from '@/api/modules/memoryPortraitSelf';
import { DEFAULT_USER_ID } from '@/constants';
import type { FirstContextQuestionId } from '@/domain/chat/first-context';

export interface AnswerRef {
  sessionId: string;
  messageId: string;
  questionId: Exclude<FirstContextQuestionId, 'preferred_name'>;
}

const itemSchema = z.object({
  id: z.string().min(1), text: z.string().trim().min(1), source: z.string(),
  assertion_id: z.string().nullable(), updated_at: z.number().nullable().optional(),
  display_status: z.enum(['complete', 'partial', 'unavailable']).optional(),
  evidence_basis: z.enum(['direct_report', 'user_confirmed', 'inferred', 'unknown']).optional(),
  basis_refs: z.array(z.string()),
});
const itemsSchema = z.object({ items: z.array(itemSchema) });
const portraitSchema = z.object({
  is_stale: z.boolean(),
  self_view: z.object({ world: z.object({ groups: z.array(itemsSchema) }), recent: itemsSchema }),
});
const eventsSchema = z.object({ items: z.array(z.object({
  event_id: z.string().min(1), source_item_id: z.string().nullable(), source: z.string(),
  author_type: z.string().nullable(), session_id: z.string().nullable(), user_id: z.string().nullable(),
  cognition_eligible: z.boolean(), deleted_at: z.number().nullish(),
})) });
type Item = z.infer<typeof itemSchema>;
export type Receipt = { items: (Item & { recent: boolean })[] };

export async function readFirstContextReceipt({ sessionId, messageId }: AnswerRef): Promise<Receipt> {
  const [rawPortrait, source] = await Promise.all([
    memoryPortraitSelfApi.get(DEFAULT_USER_ID),
    memoryApi.getL1Events({ source: 'chat', source_item_id: messageId, session_id: sessionId, user_id: DEFAULT_USER_ID, limit: 1 }),
  ]);
  const portrait = portraitSchema.parse(rawPortrait);
  const event = eventsSchema.parse(source).items.find((row) =>
    row.source === 'chat' && row.author_type === 'user' && row.user_id === DEFAULT_USER_ID
    && row.session_id === sessionId && row.source_item_id === messageId && row.cognition_eligible && row.deleted_at == null);
  if (!event || portrait.is_stale) return { items: [] };

  const supported = (item: Item) => item.display_status === 'complete'
    && (item.evidence_basis === 'direct_report' || item.evidence_basis === 'user_confirmed')
    && item.basis_refs.includes(`event:${event.event_id}`);
  const view = portrait.self_view;
  const world = view.world.groups.flatMap((group) => group.items).find(supported);
  if (world) return { items: [{ ...world, recent: false }] };
  const recent = view.recent.items.find(supported);
  return { items: recent ? [{ ...recent, recent: true }] : [] };
}

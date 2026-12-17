import { z } from 'zod';
import { api, unwrapGatewayPayload } from '@/api/client';

const path = '/memory/l2/chat-changes';
const id = z.string().trim().min(1);
const change = z.object({
  change_id: id,
  version: id,
  event_id: id,
  assertion_id: id.nullable(),
  state: z.enum(['applied', 'proposed']),
  kind: z.enum(['remember', 'address', 'communication', 'profile', 'correction', 'change', 'stop']),
  text: z.string().trim(),
  value: z.string().trim().nullable(),
  actions: z.array(z.enum(['confirm', 'dismiss', 'edit', 'reject'])),
}).refine((item) => {
  if (item.actions.includes('edit') && item.kind !== 'address') return false;
  if (item.state === 'applied' && item.actions.some((action) => action !== 'dismiss')) return false;
  if (item.kind !== 'address') return true;
  if (item.value) return true;
  return item.state === 'proposed' && item.actions.includes('edit') && !item.actions.includes('confirm');
}, 'Invalid memory change content');

const receipt = z.object({
  status: z.enum(['pending', 'ready', 'empty', 'failed']),
  items: z.array(change),
}).refine(({ items, status }) => (
  (status === 'ready') === (items.length > 0)
  && new Set(items.map((item) => item.change_id)).size === items.length
), 'Inconsistent memory change receipt');

export type ChatMemoryChange = z.infer<typeof change>;
export type ChatMemoryReceipt = z.infer<typeof receipt>;
export type ChatMemorySource = { sessionId: string; messageId: string };
export type ChatMemoryDecision = { action: 'edit'; value: string }
  | { action: 'confirm' | 'dismiss' | 'reject' };

const sourceParams = (source: ChatMemorySource) => ({
  session_id: source.sessionId,
  message_id: source.messageId,
});

export const chatMemoryChangesApi = {
  async read(source: ChatMemorySource): Promise<ChatMemoryReceipt> {
    return receipt.parse(unwrapGatewayPayload(await api.get(path, { params: sourceParams(source) })));
  },
  async resolve(
    source: ChatMemorySource,
    item: ChatMemoryChange,
    decision: ChatMemoryDecision,
  ): Promise<ChatMemoryReceipt> {
    if (!item.actions.includes(decision.action)) throw new Error('Unavailable memory action');
    const result = await api.post(`${path}/${encodeURIComponent(item.change_id)}/resolve`, {
      ...sourceParams(source),
      expected_version: item.version,
      ...decision,
    });
    return receipt.parse(unwrapGatewayPayload(result));
  },
};

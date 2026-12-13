import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';

const id = z.string().trim().min(1);
const correction = z.enum(['later_corrected', 'uncorrected', 'unknown']);
const historyEvent = z.object({
  event_id: id, timestamp: z.number(), title: z.string(), summary: z.string(), source_type: z.string(),
  compact_title: id.nullish(),
  content: z.string(), match: z.enum(['title', 'content', 'time']),
  correction_status: correction,
  correction_event_id: id.nullable(), archived: z.boolean(),
});
const coverage = z.enum(['complete', 'partial']);
const results = z.object({
  experience_search: z.enum(['available', 'unavailable']),
  events: z.array(historyEvent),
  experiences: z.array(z.object({
    experience_id: id, focus_event_id: id.nullable(), title: z.string(), title_correction_status: correction,
    time_start: z.number(), time_end: z.number(),
  })),
  next_cursor: id.nullable(), coverage,
}).refine(page => page.experiences.every(item => !item.focus_event_id ||
  page.events.some(row => !row.archived && row.event_id === item.focus_event_id)), 'Missing matched original');
const windowSchema = z.object({
  anchor: historyEvent, before: z.array(historyEvent), after: z.array(historyEvent),
  before_cursor: id.nullable(), after_cursor: id.nullable(), coverage,
});
export type HistoryEvent = z.infer<typeof historyEvent>;
export type HistoryResults = z.infer<typeof results>;
export type HistoryWindow = z.infer<typeof windowSchema>;
export interface HistoryFilter {
  source_type?: string;
  source_connection_id?: string;
  include_archived?: boolean;
}
export interface HistoryQuery extends HistoryFilter {
  query: string;
  start?: number;
  end?: number;
}

export const historyApi = {
  async find(query: HistoryQuery, cursor?: string) {
    const payload = await api.post('/timeline/find', { ...query, cursor, limit: 50 });
    return results.parse(unwrapGatewayPayload(payload));
  },
  async around(eventId: string, options: HistoryFilter & {before_cursor?: string; after_cursor?: string; limit?: number}) {
    const payload = await api.get(`/timeline/events/${encodeURIComponent(eventId)}/around`, { params: { ...options, limit: options.limit ?? 50 } });
    const page = windowSchema.parse(unwrapGatewayPayload(payload));
    if (page.anchor.event_id !== eventId) throw new Error('Unexpected history anchor');
    return page;
  },
};

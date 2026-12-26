import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';

const id = z.string().trim().min(1);
const correction = z.enum(['later_corrected', 'uncorrected', 'unknown']);
const historyEvent = z.object({
  event_id: id, timestamp: z.number(), title: z.string(), summary: z.string(), source_type: z.string(),
  compact_title: id.nullish(),
  speaker: z.object({
    role: z.enum(['owner', 'other', 'assistant', 'unknown']), name: id.nullable(),
  }).nullish(),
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
const reason = z.enum(['terms', 'semantic', 'object', 'entity', 'episode', 'nearby', 'experience', 'possible']);
const discovery = z.object({
  candidates: z.array(z.object({
    event: historyEvent.extend({
      match: z.literal('time'), correction_status: z.literal('uncorrected'), correction_event_id: z.null(),
    }),
    reasons: z.array(reason).refine(values => values.some(value => value !== 'possible') && new Set(values).size === values.length),
    can_reject: z.boolean(),
  }).transform(({reasons, ...candidate}) => ({
    ...candidate,
    possible: reasons.includes('possible'),
    reasons: reasons.filter(value => value !== 'possible'),
  }))).max(30),
  coverage, vectors: z.enum(['available', 'partial', 'unavailable', 'archive_partial']),
});

export type Discovery = z.infer<typeof discovery>;
export type DiscoveryReasons = Discovery['candidates'][number]['reasons'];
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
export type DiscoveryQuery = HistoryQuery | (HistoryFilter & {anchor_event_id: string});

export const historyApi = {
  async discover(request: DiscoveryQuery, signal: AbortSignal) {
    // Match the gateway's POST budget for full-history ranking. Exact paging
    // remains independent and the caller aborts a superseded search.
    const payload = await api.post('/timeline/discover', { ...request, limit: 30 }, {signal, timeout: 300_000});
    const page = discovery.parse(unwrapGatewayPayload(payload));
    if (page.vectors === 'archive_partial' && request.include_archived === false) {
      throw new Error('Unexpected archive coverage');
    }
    const seen = new Set('anchor_event_id' in request ? [request.anchor_event_id] : []);
    for (const {event, can_reject} of page.candidates) {
      if (seen.has(event.event_id) || (event.archived && request.include_archived === false) ||
        (can_reject && (!('anchor_event_id' in request) || event.archived)) ||
        (request.source_type && request.source_type !== event.source_type) ||
        ('start' in request && request.start !== undefined && event.timestamp < request.start) ||
        ('end' in request && request.end !== undefined && event.timestamp >= request.end)) {
        throw new Error('Unexpected related record');
      }
      seen.add(event.event_id);
    }
    return page;
  },
  async find(query: HistoryQuery, cursor?: string) {
    const payload = await api.post('/timeline/find', { ...query, cursor, limit: 50 });
    const page = results.parse(unwrapGatewayPayload(payload));
    if (query.include_archived === false && page.events.some(event => event.archived)) {
      throw new Error('Unexpected archived result');
    }
    return page;
  },
  async around(eventId: string, options: HistoryFilter & {before_cursor?: string; after_cursor?: string; limit?: number}) {
    const payload = await api.get(`/timeline/events/${encodeURIComponent(eventId)}/around`, { params: { ...options, limit: options.limit ?? 50 } });
    const page = windowSchema.parse(unwrapGatewayPayload(payload));
    if (options.include_archived === false && [page.anchor, ...page.before, ...page.after].some(event => event.archived)) {
      throw new Error('Unexpected archived neighbor');
    }
    if (page.anchor.event_id !== eventId) throw new Error('Unexpected history anchor');
    return page;
  },
};

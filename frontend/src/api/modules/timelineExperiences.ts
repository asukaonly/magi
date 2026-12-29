import { z } from 'zod';
import { api, unwrapGatewayPayload } from '../client';

const id = z.string().min(1);
const revision = z.number().nonnegative();
const correction = z.enum(['unknown','uncorrected','later_corrected']);
const evidence = z.object({
  event_id: id, timestamp: z.number(), source: z.string(), content_preview: z.string(),
  compact_title: id.nullish(),
  correction_status: correction.optional(),
});
const chapter = z.object({
  chapter_id: id, title: z.string(), event_ids: z.array(id).min(1), summary: z.string().optional(),
});
const attachment = z.string().regex(/^manual-entry-asset:\/\/[a-f0-9]{64}\.(?:jpg|png|gif|webp)$/);
const image = z.object({
  event_id: id, asset_ref: id, timestamp: z.number().finite(), source: id,
  connection_id: id.optional(), location: z.string().optional(),
}).refine(photo => photo.source === 'manual_entry'
  ? !photo.connection_id && attachment.safeParse(photo.asset_ref).success
  : !!photo.connection_id && /^source-object:\/\/[A-Za-z0-9_-]{1,128}\.[a-f0-9]{64}$/.test(photo.asset_ref)
    && photo.asset_ref.startsWith('source-object://' + photo.event_id + '.'));
export { image as experienceImageSchema };
const experience = z.object({
  cover_candidates: z.array(image).optional(),
  experience_id: id, status: z.enum(['active', 'hidden']), progress: z.enum(['ongoing', 'completed']),
  title: z.string().nullish(), display_title: z.string(), title_correction_status: correction,
  user_label: z.string().nullish(),
  user_note: z.string().nullish(), user_pinned: z.boolean(), user_cover_asset_ref: attachment.nullish(),
  time_start: z.number(), time_end: z.number(), source_event_count: z.number().int().nonnegative(),
});
const listEntry = experience.extend({
  latest_evidence: evidence, chapter_titles: z.array(z.string()),
});
const section = z.object({
  images: z.array(image).optional(),
  chapter_id: id.nullable(), count: z.number().int().positive(), records: z.array(evidence).min(1).max(8),
});
const detail = experience.extend({
  reading_sections: z.array(section).min(1), source_event_ids: z.array(id).min(1),
  version: id, annotation_revision: z.string().regex(/^[0-9a-f]{64}$/),
  decision_revision: revision, structure_revision: revision, chapters: z.array(chapter),
  review_rejected: z.boolean(), excluded_event_ids: z.array(id), excluded_evidence: z.array(evidence),
  experience_review: z.object({ content: z.string() }).nullish(),
  review_status: z.enum(['idle','queued','ready','failed']).optional(),
  review_preview: z.object({ preview_id: id, content: z.string() }).nullish(),
});
const draftSummary = z.object({
  draft_id: id, title: z.string(), time_start: z.number(), time_end: z.number(),
  display_title: z.string(), title_correction_status: correction,
  source_event_count: z.number().int().nonnegative(),
  user_cover_asset_ref: attachment.nullish(),
});
const draft = draftSummary.extend({
  suggestion: z.boolean(), target_changed: z.boolean(),
  target_members: z.object({existing: z.array(id), excluded: z.array(id)}),
  user_note: z.string(), revision, event_ids: z.array(id), evidence: z.array(evidence),
  target_experience_id: id.nullish(),
});
const comparisonDay = z.object({
  anchor_id: id,
  records: z.array(z.object({
    event_id: id, timestamp: z.number().finite(), title: id.max(240), source: z.string(),
  })).min(1).max(5),
}).refine(day => day.records.some(row => row.event_id === day.anchor_id));
const suggestion = z.object({
  target_experience_title: z.string().nullish(),
  outside_count: z.number().int().positive().max(4999).optional(),
  comparison: z.tuple([comparisonDay, comparisonDay]).optional(),
  feedback_kind: z.enum(['less', 'dismiss', 'unrelated']).optional(),
  suggestion_id: id, input_fingerprint: id, reason: z.enum(['url', 'track', 'github', 'object', 'continuation', 'topic', 'related_update']),
  title: z.string(), time_start: z.number(), time_end: z.number(), event_ids: z.array(id),
  target_experience_id: id.nullish(), evidence: z.array(evidence),
});
const organization = z.object({
  enabled: z.boolean(), model_enabled: z.boolean(),
  status: z.enum(['ready', 'disabled', 'running', 'failed']), updated_at: z.number().nullable(),
});
const ok = z.object({ ok: z.literal(true) });
const page = <T extends z.ZodType>(item: T) => z.object({ items: z.array(item), next_cursor: id.nullable() });
export type ExperienceImage = z.infer<typeof image>;
export type Experience = z.infer<typeof experience>;
export type ExperienceDetail = z.infer<typeof detail>;
export type Evidence = z.infer<typeof evidence>;
export type Chapter = z.infer<typeof chapter>;
export type DraftSummary = z.infer<typeof draftSummary>;
export type Draft = z.infer<typeof draft>;
export type Suggestion = z.infer<typeof suggestion>;
export type Organization = z.infer<typeof organization>;
export type ExperienceFilter = 'all' | 'ongoing' | 'completed' | 'hidden';
export type ExperienceAction =
  | {action: 'remove' | 'restore' | 'add'; event_ids: string[]}
  | {action: 'chapters'; chapters: Chapter[]}
  | {action: 'complete' | 'reopen' | 'hide' | 'unhide'}
  | {action: 'delete'; confirmed: true};
export type DraftInput = {
  event_ids?: string[]; include_related?: boolean; time_start?: number; time_end?: number;
  target_experience_id?: string | null; suggestion_id?: string; input_fingerprint?: string;
};
export type DraftEdits = Partial<Pick<Draft, 'title' | 'user_note' | 'event_ids' | 'target_experience_id'>> & {clear_cover?: boolean; manual?: true};
export type Annotations = Partial<Pick<Experience, 'user_label' | 'user_note' | 'user_pinned'>> & {clear_cover?: boolean};

const path = (value: string) => `/timeline/experiences/${encodeURIComponent(value)}`;
const draftPath = (value: string) => `/timeline/drafts/${encodeURIComponent(value)}`;
const readDetail = (key: string, data: unknown) => {
  const result = detail.parse(data);
  if (result.experience_id !== key) throw new Error('Unexpected experience identity');
  const members = new Set(result.source_event_ids);
  const chapters = new Map(result.chapters.flatMap(chapter =>
    chapter.event_ids.map(event => [event, chapter.chapter_id] as const)));
  const validCover = result.cover_candidates?.every(photo => members.has(photo.event_id)) ?? true;
  if (!validCover || result.reading_sections.some(group => group.images?.some(photo =>
    !members.has(photo.event_id) || (chapters.get(photo.event_id) ?? null) !== group.chapter_id))) {
    throw new Error('Experience photo does not belong to this section');
  }
  return result;
};
const readDraft = (key: string, data: unknown) => {
  const result = draft.parse(data);
  if (result.draft_id !== key) throw new Error('Unexpected draft identity');
  return result;
};
async function cover(url: string, file: File, version: number | string) {
  const form = new FormData();
  form.append('expected_revision', String(version));
  form.append('file', file);
  return unwrapGatewayPayload(await api.post(`${url}/cover`, form, { headers: { 'Content-Type': 'multipart/form-data' } }));
}
const versions = (item: ExperienceDetail) => ({
  expected_structure_revision: item.structure_revision, expected_decision_revision: item.decision_revision,
});

export const experienceApi = {
  async list(filter: ExperienceFilter, cursor?: string) {
    const params = {
      limit: 30, cursor, status: filter === 'hidden' ? 'hidden' : 'active',
      progress: filter === 'ongoing' || filter === 'completed' ? filter : undefined,
    };
    return page(listEntry).parse(unwrapGatewayPayload(await api.get('/timeline/experiences', { params })));
  },
  async get(key: string, hidden: boolean, eventId?: string) {
    return readDetail(key, unwrapGatewayPayload(await api.get(path(key), {params: {include_hidden: hidden, focus_event_id: eventId}})));
  },
  async evidence(key: string, expectedVersion: string, hidden: boolean, cursor?: string, chapter?: string | null, focus?: string) {
    const params = {
      limit: 50, cursor, include_hidden: hidden,
      ...(focus ? {focus_event_id: focus} : {}),
      ...(chapter === null ? {unassigned: true} : {chapter_id: chapter}),
    };
    const result = page(evidence).extend({version:id, previous_cursor: id.nullable()})
      .parse(unwrapGatewayPayload(await api.get(`${path(key)}/evidence`, { params })));
    if (result.version !== expectedVersion) throw new Error('Experience evidence changed');
    return result;
  },
  async annotate(item: ExperienceDetail, changes: Annotations) {
    const result = await api.patch(path(item.experience_id), { ...changes, expected_revision: item.annotation_revision });
    return readDetail(item.experience_id, unwrapGatewayPayload(result));
  },
  async upload(item: ExperienceDetail, file: File) {
    return readDetail(item.experience_id, await cover(path(item.experience_id), file, item.annotation_revision));
  },
  async apply(item: ExperienceDetail, change: ExperienceAction, key: string) {
    const payload = { ...versions(item), ...change, experience_id: item.experience_id, idempotency_key: key };
    return ok.parse(unwrapGatewayPayload(await api.post('/timeline/experiences/apply', payload)));
  },
  async review(item: ExperienceDetail, action: 'request' | 'accept' | 'reject', key: string) {
    const payload = { ...versions(item), action, idempotency_key: key, preview_id: action === 'accept' ? item.review_preview?.preview_id : undefined };
    return ok.extend({ task_id: id.nullish() }).parse(unwrapGatewayPayload(await api.post(`${path(item.experience_id)}/review`, payload)));
  },
  async drafts(cursor?: string) {
    return page(draftSummary).parse(unwrapGatewayPayload(await api.get('/timeline/drafts', { params: { limit: 30, cursor } })));
  },
  async createDraft(input: DraftInput, key: string) {
    return draft.parse(unwrapGatewayPayload(await api.post('/timeline/drafts', { ...input, idempotency_key: key })));
  },
  async draft(key: string) {
    return readDraft(key, unwrapGatewayPayload(await api.get(draftPath(key))));
  },
  async editDraft(item: Draft, edits: DraftEdits, key: string) {
    const payload = { ...edits, expected_revision: item.revision, idempotency_key: key };
    return readDraft(item.draft_id, unwrapGatewayPayload(await api.patch(draftPath(item.draft_id), payload)));
  },
  async draftCover(item: Draft, file: File) {
    return readDraft(item.draft_id, await cover(draftPath(item.draft_id), file, item.revision));
  },
  async commit(item: Draft, key: string) {
    const result = await api.post(`${draftPath(item.draft_id)}/commit`, { expected_revision: item.revision, idempotency_key: key });
    return detail.parse(unwrapGatewayPayload(result));
  },
  async discard(item: Draft) {
    const result = await api.delete(draftPath(item.draft_id), { data: { expected_revision: item.revision } });
    return ok.parse(unwrapGatewayPayload(result));
  },
  async suggestions(dismissed = false, range?: {start: number; end: number; timezone?: string}, cursor?: string, targetExperienceId?: string) {
    const response = await api.get('/timeline/suggestions', {params: {limit: 3, dismissed, ...range, cursor, target_experience_id: targetExperienceId}});
    const result = page(suggestion).parse(unwrapGatewayPayload(response));
    for (const row of result.items) {
      if (dismissed && !row.feedback_kind) throw new Error('Missing feedback scope');
      if (row.feedback_kind === 'unrelated' && (!dismissed || row.event_ids.length !== 2 ||
        new Set(row.event_ids).size !== 2 || row.evidence.length !== 2 ||
        row.evidence.some((event, index) => event.event_id !== row.event_ids[index]))) {
        throw new Error('Unexpected pair feedback');
      }
      if (targetExperienceId && row.target_experience_id !== targetExperienceId) {
        throw new Error('Unexpected continuation target');
      }
      if (row.reason === 'topic' || row.reason === 'related_update') {
        if ((row.reason === 'related_update') !== Boolean(row.target_experience_id)
          || (row.reason === 'related_update' && (!targetExperienceId || row.comparison))
          || row.outside_count || row.event_ids.length > 4
          || row.event_ids.length < (row.reason === 'topic' ? 2 : 1)
          || new Set(row.event_ids).size !== row.event_ids.length
          || row.event_ids.length !== row.evidence.length
          || row.evidence.some((record, index) => record.event_id !== row.event_ids[index] || record.correction_status !== 'uncorrected')) {
          throw new Error('Inconsistent topic evidence');
        }
      }
      if (row.outside_count && (!range || row.event_ids.length + row.outside_count > 5000)) {
        throw new Error('Unexpected suggestion range');
      }
      if (range && row.evidence.some(record => record.timestamp < range.start || record.timestamp >= range.end)) {
        throw new Error('Unexpected records outside calendar range');
      }
      if (row.comparison && (
        row.comparison[0].anchor_id === row.comparison[1].anchor_id
        || row.comparison.some(day => !row.event_ids.includes(day.anchor_id))
      )) throw new Error('Unexpected comparison evidence');
    }
    return result;
  },
  async feedback(item: Pick<Suggestion, 'event_ids' | 'feedback_kind'>, action: 'undo' | 'dismiss' | 'less' | 'unrelated') {
    if (action === 'undo' && !item.feedback_kind) throw new Error('Missing feedback scope');
    const payload = {
      action, event_ids: item.event_ids,
      ...(action === 'undo' && item.feedback_kind ? {feedback_kind: item.feedback_kind} : {}),
    };
    const result = ok.parse(unwrapGatewayPayload(await api.post('/timeline/revisit-feedback', payload)));
    if (!result.ok) throw new Error('Feedback was not applied');
    return result;
  },
  async organization(changes?: {enabled?: boolean; model_enabled?: boolean; refresh?: boolean}) {
    const url = '/timeline/organization';
    return organization.parse(unwrapGatewayPayload(changes ? await api.post(url, changes) : await api.get(url)));
  },
};

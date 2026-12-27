import { z } from 'zod';
import { demoCast } from './companion';

// The visit is served by a separate worker and has no deployment or product API scope.
const revision = z.string().regex(/^[0-9a-f]{32}$/);
const id = z.string().regex(/^[a-z0-9-]{1,48}$/);
const date = z.iso.date();
const text = z.string();
const count = z.number().int().nonnegative();
const refs = z.array(id);
const source = z.enum(['browser', 'music', 'photo', 'calendar', 'git', 'chat', 'note']);
const scale = z.enum(['day', 'week', 'month']);
const observation = { id, at: z.iso.datetime({ offset: true }) };
const chat = {
  ...observation, source: z.literal('chat'), thread: id, text,
};
const userMessage = z.object({ ...chat, role: z.literal('user') });
const reply = z.object({
  ...chat, id: z.string().regex(/^[0-9]{4}-[0-9]{4}\.a$/),
  role: z.literal('assistant'), reply_to: id, refs,
});
const original = z.discriminatedUnion('source', [
  userMessage,
  z.object({ ...observation, source: z.literal('browser'), title: text, site: text }),
  z.object({
    ...observation, source: z.literal('music'), artist: text, title: text,
    kind: z.enum(['latest_track_update', 'local_recording']),
  }),
  z.object({ ...observation, source: z.literal('photo'), place: text.optional() }),
  z.object({ ...observation, source: z.literal('calendar'), title: text, start: text, minutes: count }),
  z.object({ ...observation, source: z.literal('git'), repo: text, title: text }),
  z.object({ ...observation, source: z.literal('note'), text }),
]);
// An assistant reply can accompany an original but can never support a claim.
const record = z.union([original, reply]);
const part = z.object({
  kind: z.enum(['fact', 'likely', 'suggest', 'limit', 'collection', 'input', 'action', 'respond']),
  text, refs: refs.optional(),
});
const turn = z.object({
  id, user: text, parts: z.array(part).min(1), origin: z.literal('scripted'),
});
const prompt = z.object({ id, user: text, after: id.nullable() });
const action = z.object({ to: id, title: text.optional() });
const passage = z.object({ text, refs });
const story = z.object({
  id, title: text, short: text, hook: text, beats: z.array(passage),
  dialogues: refs, memories: refs, experiences: refs, related: refs, branch: id.optional(),
});
// Keep the offline artwork and pre-visit labels paired with the shipped edition.
const castMemberNames = (names: typeof demoCast.zh) => z.object({
  user: z.literal(names.user), assistant: z.literal(names.assistant), seed: z.literal(names.seed),
});
const edition = z.object({
  schema: z.literal(1), id: z.literal('cheng-90'), fictional: z.literal(true), title: text,
  locale: text, begins: date, as_of: z.iso.datetime({ offset: true }),
  zones: z.array(z.object({ since: text, zone: text })), days: z.array(text),
  sources: z.record(source, count), threads: z.record(id, text),
  cast: z.object({ zh: castMemberNames(demoCast.zh), en: castMemberNames(demoCast.en) }),
});
const state = z.object({
  revision, edition, mode: z.literal('offline_sample'), answers: z.literal('scripted'),
  search: z.literal('local_keyword'), days: z.array(z.object({ date, count })).length(90),
  stories: z.array(story).min(1), prompts: z.array(prompt), actions: z.record(id, z.array(action)),
  decisions: z.record(id, id), transcript: z.array(turn),
});
const recap = passage.extend({ id, title: text, start: date, end: date });
const memory = passage.extend({
  id, label: text, state: z.enum(['current', 'observed', 'dated', 'pending']),
  history: z.array(passage).optional(),
});
const entity = z.object({ id, kind: text, name: text, refs });
const memories = z.object({
  revision, origin: z.literal('curated'), items: z.array(memory),
  entities: z.array(entity), recaps: z.array(recap),
});
const chapter = passage.extend({ title: text, start: date, end: date, refs: refs.min(1) })
  .refine(item => item.start <= item.end);
const experience = z.object({
  id, title: text, status: z.enum(['ongoing', 'completed']), chapters: z.array(chapter).min(1),
});
const suggestion = passage.extend({ id, title: text, kind: z.enum(['new', 'append']), target: id.optional() });
const experiences = z.object({ revision, saved: z.array(experience), suggestions: z.array(suggestion) });

// Project just the reader-facing fields of the real timeline viewport.
const link = z.object({ experience_id: id, title: text });
const period = z.object({
  start: z.number(), end: z.number(), target_start: z.number(), scale: z.enum(['day', 'week']),
  source_types: z.array(source), event_count: count,
});
const viewport = z.object({
  viewport: z.object({ start: z.number(), end: z.number(), scale, timezone: text }),
  summary: z.object({ event_count: count }),
  source_mix: z.array(z.object({ source_type: source, event_count: count })),
  clusters: z.array(z.object({
    source_event_ids: refs, experiences: z.array(link.extend({ event_id: id })).optional(),
  })),
  period_review: z.object({
    periods: z.array(period), reading: z.object({ stories: z.array(link) }),
  }).optional(),
});
const timeline = z.object({
  revision, date, scale, records: z.array(record), recaps: z.array(recap), viewport,
});
const thread = z.object({ revision, messages: z.array(z.union([userMessage, reply])) });
const evidence = z.object({ revision, records: z.array(original) });
const search = evidence.extend({ next_cursor: text.nullable(), partial: z.boolean() });

// The worker deduplicates references in first-mention order. A plausible but
// unrelated original must never appear in the reader as supporting evidence.
export function matchesEvidence(ids: string[], records: DemoOriginal[]): boolean {
  const expected = [...new Set(ids)];
  return expected.length === records.length && records.every((r, i) => r.id === expected[i]);
}

function hasTurnEvidence(data: { turn?: DemoTurn; evidence?: DemoOriginal[] }): boolean {
  if (!data.turn) return data.evidence === undefined;
  const ids = data.turn.parts.flatMap(p => p.refs ?? []);
  return data.evidence !== undefined && matchesEvidence(ids, data.evidence);
}

const ask = z.object({ revision, turn, evidence: z.array(original) }).refine(hasTurnEvidence);
const decision = z.object({
  revision, id, decision: id, effect: text.nullable(), turn: turn.optional(), evidence: z.array(original).optional(),
}).refine(hasTurnEvidence);

export const demoResponses = { state, memories, experiences, timeline, thread, evidence, search, ask, decision };
export const demoRequests = {
  id, date, scale,
  evidence: z.object({ ids: refs.min(1).max(100) }),
  search: z.strictObject({
    query: text.max(128).optional(), source: source.nullish(), start: date.nullish(), end: date.nullish(),
    cursor: text.min(1).max(128).nullish(), limit: z.number().int().min(1).max(100).optional(),
  }),
  ask: z.object({ id, revision }),
  decision: z.object({ id, action: id, revision }),
  reset: z.object({ revision }),
};

export type DemoSource = z.infer<typeof source>;
export type DemoScale = z.infer<typeof scale>;
export type DemoRecord = z.infer<typeof record>;
export type DemoOriginal = z.infer<typeof original>;
export type DemoTurn = z.infer<typeof turn>;
export type DemoPrompt = z.infer<typeof prompt>;
export type DemoStory = z.infer<typeof story>;
export type DemoPart = z.infer<typeof part>;
export type DemoAction = z.infer<typeof action>;
export type DemoState = z.infer<typeof state>;
export type DemoMemory = z.infer<typeof memory>;
export type DemoEntity = z.infer<typeof entity>;
export type DemoRecap = z.infer<typeof recap>;
export type DemoMemories = z.infer<typeof memories>;
export type DemoExperience = z.infer<typeof experience>;
export type DemoSuggestion = z.infer<typeof suggestion>;
export type DemoChapter = z.infer<typeof chapter>;
export type DemoExperiences = z.infer<typeof experiences>;
export type DemoTimeline = z.infer<typeof timeline>;
export type DemoThread = z.infer<typeof thread>;
export type DemoEvidence = z.infer<typeof evidence>;
export type DemoSearch = z.infer<typeof search>;
export type DemoSearchParams = z.infer<typeof demoRequests.search>;
export type DemoAsk = z.infer<typeof ask>;
export type DemoDecision = z.infer<typeof decision>;

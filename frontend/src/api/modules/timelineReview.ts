import { z } from 'zod';
import { getCurrentPeriodStart, getPeriodEnd, monthKeyForDate, recentAlbumWindow } from '@/domain/timeline/calendarWindow';
import { api, unwrapGatewayPayload } from '../client';
import type { AlbumDates } from './timelineAlbum';

export const reviewFamilies = ['notes', 'chat', 'browser', 'music', 'git'] as const;
const family = z.enum(reviewFamilies);
export type ReviewFamily = z.infer<typeof family>;
const grant = z.object({
  read: z.array(family).min(1).max(reviewFamilies.length),
  share: z.array(family).max(reviewFamilies.length - 1),
}).strict().refine(({read, share}) =>
  new Set(read).size === read.length && new Set(share).size === share.length &&
  share.every(key => key !== 'git' && read.includes(key)),
);
export type ReviewGrant = z.infer<typeof grant>;
const handle = z.string().regex(/^[\w-]{43}$/);
const id = z.string().min(1).max(512).refine(value => value === value.trim());
const original = z.object({
  event_id: id, source: id, timestamp: z.number().finite(),
  kind: z.enum(['note', 'words', 'title', 'directions', 'search', 'track', 'operation']),
  text: z.string().trim().min(1).max(180), detail: z.string().max(180),
  origin: z.string().max(24), album: z.string().max(100),
}).strict();
export type ReviewOriginal = z.infer<typeof original>;
const count = z.number().int().nonnegative().max(48_000);
const coverage = z.object({
  family, readable: count, shareable: count, missing_metadata: count, partial: z.boolean(),
}).strict();
const offer = z.object({
  token: handle, recipient: id.max(160), local: z.boolean(),
  count: count.positive(), estimated_tokens: z.number().int().positive(),
}).strict();
const view = z.object({
  start: z.number().finite(), end: z.number().finite(),
  coverage: z.array(coverage).min(1).max(reviewFamilies.length),
  passages: z.array(z.array(original).min(1).max(5)).max(10),
  offer: offer.nullable(), receipt: handle.nullable(),
  blocked: z.enum(['empty', 'incomplete', 'too_large', 'unavailable', 'restricted']).nullable(),
}).strict();
const edition = z.object({
  version: handle, read: z.array(family), share: z.array(family),
}).strict().refine(({read, share}) => grant.safeParse({read, share}).success);
const editionResponse = z.object({edition: edition.nullable()}).strict();

export type ReviewView = z.infer<typeof view>;
export type ReviewEdition = z.infer<typeof edition>;
export type ReviewWindow = AlbumDates & { timezone: string; start: number; end: number };
export type ReviewAction = {intent: 'read' | 'prepare'} | {intent: 'open' | 'select' | 'resume'; token: string};
type EditionAction = {intent: 'status'} | {intent: 'save'; receipt: string; previous: string | null}
  | {intent: 'remove'; previous: string};

const sources: Record<ReviewFamily, readonly string[]> = {
  notes: ['manual_entry', 'note'], chat: ['chat', 'history_import'],
  browser: ['browser', 'browser_history', 'chrome_history', 'edge_history', 'firefox_history',
    'safari_history', 'brave_history', 'arc_history'],
  music: ['netease_music', 'music', 'apple_music', 'spotify', 'qq_music'],
  git: ['git_activity'],
};
const kinds: Record<ReviewOriginal['kind'], ReviewFamily> = {
  note: 'notes', words: 'chat', title: 'browser', directions: 'browser',
  search: 'browser', track: 'music', operation: 'git',
};
const operations = new Set(['commit', 'initial_commit', 'merge_commit', 'amend', 'merge', 'checkout',
  'pull', 'rebase', 'reset', 'clone', 'branch', 'cherry-pick', 'stash']);
const musicOrigins = new Set(['search', 'album', 'artist', 'other', 'radio', 'playlist', 'manual', 'liked', 'local']);

function check(condition: boolean): void {
  if (!condition) throw new Error('Unexpected timeline review scope');
}

function dates(period: ReviewWindow) {
  const {start, end, month, recent_through, timezone} = period;
  check(!!timezone && end > start);
  if (recent_through) {
    const recent = recentAlbumWindow();
    check(!month && recent_through === recent.through && start === recent.start && end === recent.end);
    return {recent_through, timezone};
  }
  check(monthKeyForDate(start) === month && start === getCurrentPeriodStart('month', new Date(start * 1000))
    && end === getPeriodEnd('month', start));
  return {month, timezone};
}

export function closedMonth(period: ReviewWindow): boolean {
  return !!period.month && period.end <= Date.now() / 1000;
}

function checkProjection(row: ReviewOriginal, key: ReviewFamily): void {
  check(sources[key].includes(row.source));
  if (key === 'music') {
    check(musicOrigins.has(row.origin) && row.detail.length <= 100);
  } else if (key === 'git') {
    check(!row.album && operations.has(row.origin));
  } else {
    const merged = row.kind === 'title' && row.origin === 'grouped';
    check(!row.detail && !row.album && (!row.origin || merged));
  }
}

function verify(result: ReviewView, period: ReviewWindow, scope: ReviewGrant, action: ReviewAction): void {
  check(result.start === period.start && result.end === period.end);
  const preparing = action.intent === 'prepare';
  if (preparing) {
    check(!!result.offer !== !!result.blocked && !result.passages.length && !result.receipt);
  } else {
    check(!result.offer && !result.blocked);
  }
  const counts = new Map<ReviewFamily, number>();
  let allowed = 0;
  const modelResult = scope.share.length > 0;
  for (const item of result.coverage) {
    const key = item.family;
    check(scope.read.includes(key) && !counts.has(key) && item.shareable <= item.readable &&
      (!item.shareable || scope.share.includes(key)) && (!item.missing_metadata || key === 'music'));
    if (result.offer && scope.share.includes(key)) check(!item.partial);
    allowed += item.shareable;
    counts.set(key, modelResult ? item.shareable : item.readable);
  }
  check(counts.size === scope.read.length && (!result.offer || result.offer.count === allowed));
  if (result.receipt) {
    check(action.intent !== 'open' && !!result.passages.length
      && !result.coverage.some(item => item.partial));
  }
  if (action.intent === 'resume') check(result.receipt === action.token);
  if (action.intent === 'open') check(!!result.passages.length);
  const seen = new Set<string>();
  for (const passage of result.passages) {
    let previous = period.start;
    for (const row of passage) {
      const key = kinds[row.kind];
      const remaining = counts.get(key) ?? 0;
      check(remaining > 0 && !seen.has(row.event_id) && row.timestamp >= previous && row.timestamp < period.end);
      checkProjection(row, key);
      seen.add(row.event_id);
      counts.set(key, remaining - 1);
      previous = row.timestamp;
    }
  }
}

export async function readReview(
  period: ReviewWindow, scope: ReviewGrant, action: ReviewAction, signal: AbortSignal,
): Promise<ReviewView> {
  const {read, share} = grant.parse(scope);
  const {intent} = action;
  if (intent === 'open') check(closedMonth(period));
  else if (intent !== 'resume') check((intent === 'read') === !share.length);
  const confirmation = 'token' in action ? {token: handle.parse(action.token)} : {};
  const response = await api.post('/timeline/album/review', {
    ...dates(period), read, share, intent, ...confirmation,
  }, {signal, timeout: intent === 'select' ? 120_000 : 45_000});
  const result = view.parse(unwrapGatewayPayload(response));
  verify(result, period, {read, share}, action);
  return result;
}

export async function cancelReview(token: string): Promise<void> {
  await api.post('/timeline/album/review/cancel', {token: handle.parse(token)}, {timeout: 10_000});
}

export async function editionAction(
  period: ReviewWindow, action: EditionAction, signal: AbortSignal,
): Promise<ReviewEdition | null> {
  check(closedMonth(period));
  const {intent} = action;
  const previous = intent === 'status' ? {} : {previous: handle.nullable().parse(action.previous)};
  const receipt = intent === 'save' ? {receipt: handle.parse(action.receipt)} : {};
  const response = await api.post('/timeline/album/edition', {
    ...dates(period), intent, ...previous, ...receipt,
  }, {signal, timeout: 45_000});
  const result = editionResponse.parse(unwrapGatewayPayload(response)).edition;
  if (intent === 'save') check(!!result && result.version !== action.previous);
  if (intent === 'remove') check(!result);
  return result;
}

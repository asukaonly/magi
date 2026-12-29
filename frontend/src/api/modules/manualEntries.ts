import { APP_EVENTS, dispatchCustomAppEvent } from '@/constants/events';
import { api, unwrapGatewayPayload } from '../client';

/** Valence labels matching MoodCalendar's color palette. */
export type MoodValence = 'warm' | 'bright' | 'neutral' | 'cool' | 'tense';

/** Ambient weather snapshot resolved against Open-Meteo at the entry's
 *  event_at + nearest location sample. `code` is a WMO weather code
 *  (see WMO_EMOJI). Null on the entry when the fetcher couldn't resolve
 *  coords or reach the API — render the chip conditionally. */
export interface ManualEntryWeather {
  code: number;
  temp_c: number;
  fetched_at: number;
}

export interface ManualEntry {
  entry_id: string;
  revision: string;
  created_at: number;
  event_at: number;
  kind: 'quick' | 'rich';
  body: string;
  /** ProseMirror JSON document for the rich-text editor (Phase B-2).
   *  Null means render `body` as plain text. Keep both in sync on save:
   *  the canonical text projection in `body` is what L1 / search /
   *  diary LLM read, while `body_doc` preserves formatting fidelity. */
  body_doc: Record<string, unknown> | null;
  mood: MoodValence | null;
  location_label: string | null;
  location_lat: number | null;
  location_lng: number | null;
  /** List of ``manual-entry-asset://<sha>.<ext>`` refs. Resolved via the
   *  existing /api/timeline/asset/{ref:path} route. */
  attachments: string[];
  exclude_from_llm: boolean;
  user_pinned: boolean;
  deleted_at: number | null;
  l1_event_id: string | null;
  weather: ManualEntryWeather | null;
}

/** WMO weather code → emoji. Mirrored from the backend WMO_CATEGORY
 *  table; keep both sides in sync when adding codes. Codes outside the
 *  table fall back to the rendering caller (which can decide to drop
 *  the chip rather than show a generic ❓). */
export const WMO_EMOJI: Record<number, string> = {
  0: '☀️',
  1: '🌤️',
  2: '⛅',
  3: '☁️',
  45: '🌫️',
  48: '🌫️',
  51: '🌦️',
  53: '🌦️',
  55: '🌦️',
  56: '🌦️',
  57: '🌦️',
  61: '🌧️',
  63: '🌧️',
  65: '🌧️',
  66: '🌧️',
  67: '🌧️',
  71: '🌨️',
  73: '🌨️',
  75: '🌨️',
  77: '🌨️',
  80: '🌧️',
  81: '🌧️',
  82: '🌧️',
  85: '🌨️',
  86: '🌨️',
  95: '⛈️',
  96: '⛈️',
  99: '⛈️',
};

export function weatherEmoji(code: number | null | undefined): string | null {
  if (code == null) return null;
  return WMO_EMOJI[code] ?? null;
}

export interface ListManualEntriesOptions {
  timeStart: number;
  timeEnd: number;
  includeDeleted?: boolean;
  limit?: number;
}

export interface ManualEntryCreate {
  /** Stable client-owned identity. Reuse it when retrying the same draft. */
  entry_id: string;
  body: string;
  /** Optional ProseMirror JSON; if set, the entry round-trips with
   *  formatting preserved. Both fields are derived from the same
   *  editor state on save (plain text via editor.getText(), JSON via
   *  editor.getJSON()). */
  body_doc?: Record<string, unknown> | null;
  /** Unix seconds; defaults to now server-side when undefined. */
  event_at?: number;
  mood?: MoodValence | null;
  location_label?: string | null;
  location_lat?: number | null;
  location_lng?: number | null;
  attachment_refs?: string[];
  exclude_from_llm?: boolean;
}

export interface ManualEntryCreateResult extends ManualEntry {
  /** Whether recall-ready memory is linked or will be completed in the background. */
  memory_status: 'ready' | 'pending';
}

export interface ManualEntryUpdate {
  expected_revision: string;
  body?: string;
  body_doc?: Record<string, unknown> | null;
  /** Explicit flag to clear body_doc — JSON docs don't have a natural
   *  empty form, so we can't reuse the empty-string-clears convention. */
  clear_body_doc?: boolean;
  clear_weather?: boolean;
  event_at?: number;
  /** Empty string clears the mood server-side; undefined leaves untouched. */
  mood?: MoodValence | '' | null;
  attachment_refs?: string[];
  exclude_from_llm?: boolean;
  user_pinned?: boolean;
  /** Empty string clears the location label server-side; undefined leaves
   *  untouched. Same empty-string-clears convention as mood. */
  location_label?: string | null;
}

export interface AssetUploadResponse {
  asset_ref: string;
  content_type: string;
  byte_size: number;
}

const requireEntry = <T extends ManualEntry>(entry: T, entryId: string, expectedExclusion?: boolean): T => {
  if (
    !entry || entry.entry_id !== entryId ||
    typeof entry.revision !== 'string' || !/^[a-f0-9]{64}$/.test(entry.revision) ||
    typeof entry.exclude_from_llm !== 'boolean' ||
    (expectedExclusion !== undefined && entry.exclude_from_llm !== expectedExclusion)
  ) {
    throw new Error('Invalid manual entry snapshot');
  }
  return entry;
};

function invalidateAfterWithdrawal(): void {
  // A note can be durably withdrawn before the client receives a cleanup error.
  dispatchCustomAppEvent(APP_EVENTS.CENTER_STATE_CHANGED, { resource: 'memory' });
}

export const manualEntriesApi = {
  async get(entryId: string): Promise<ManualEntry> {
    const response = await api.get<ManualEntry>(`/memory/manual-entries/${encodeURIComponent(entryId)}`);
    return requireEntry(unwrapGatewayPayload(response), entryId);
  },
  async list({
    timeStart, timeEnd, includeDeleted = false, limit = 500,
  }: ListManualEntriesOptions): Promise<ManualEntry[]> {
    const response = await api.get<{ items: ManualEntry[] }>(
      `/memory/manual-entries`,
      {
        params: {
          time_start: timeStart,
          time_end: timeEnd,
          include_deleted: includeDeleted,
          limit,
        },
      },
    );
    const data = unwrapGatewayPayload(response);
    return data.items || [];
  },

  async create(body: ManualEntryCreate): Promise<ManualEntryCreateResult> {
    const response = await api.post<ManualEntryCreateResult>(
      `/memory/manual-entries`,
      body,
    );
    return requireEntry(unwrapGatewayPayload(response), body.entry_id, body.exclude_from_llm);
  },

  async update(entryId: string, patch: ManualEntryUpdate): Promise<ManualEntry> {
    const response = await api.patch<ManualEntry>(
      `/memory/manual-entries/${encodeURIComponent(entryId)}`,
      patch,
    ).finally(patch.exclude_from_llm ? invalidateAfterWithdrawal : undefined);
    const entry = requireEntry(unwrapGatewayPayload(response), entryId, patch.exclude_from_llm);
    if (patch.clear_body_doc && entry.body_doc !== null) {
      throw new Error('Manual entry update did not clear formatted content');
    }
    if (patch.clear_weather && entry.weather !== null) {
      throw new Error('Manual entry update did not clear weather');
    }
    return entry;
  },

  async remove(entryId: string): Promise<void> {
    await api.delete(`/memory/manual-entries/${encodeURIComponent(entryId)}`).finally(invalidateAfterWithdrawal);
  },

  /**
   * Clear the auto-resolved weather snapshot. Idempotent — safe to call
   * even when the entry has no weather attached. Returns the updated
   * entry (with `weather: null`).
   */
  async clearWeather(entryId: string): Promise<ManualEntry> {
    const response = await api.delete<ManualEntry>(
      `/memory/manual-entries/${encodeURIComponent(entryId)}/weather`,
    );
    return requireEntry(unwrapGatewayPayload(response), entryId);
  },

  /**
   * Upload a single image and get back a content-addressed asset_ref.
   * Pass the ref to `create()` / `update()` via `attachment_refs`.
   */
  async uploadAsset(
    file: File,
    options: { signal?: AbortSignal } = {},
  ): Promise<AssetUploadResponse> {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post<AssetUploadResponse>(
      `/memory/manual-entries/assets`,
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
        signal: options.signal,
      },
    );
    const attachment = unwrapGatewayPayload(response);
    if (typeof attachment?.asset_ref !== 'string' || !attachment.asset_ref.trim()) {
      throw new Error('Manual entry upload returned no asset reference');
    }
    return attachment;
  },
};

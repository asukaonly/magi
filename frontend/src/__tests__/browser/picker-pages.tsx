import { createRoot } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router';
import '@/index.css';
import '@/i18n';
import { manualEntriesApi } from '@/api/modules/manualEntries';
import { memoryApi } from '@/api/modules/memory';
import { personalTasksApi } from '@/api/modules/personalTasks';
import { sourcesApi } from '@/api/modules/sources';
import { timelineApi } from '@/api/modules/timeline';
import { AppTitleBar } from '@/components/layout/AppTitleBar';
import { TimelinePage } from '@/pages/Timeline';
import MemorySourceDetailPage from '@/pages/memory-pages/MemorySourceDetailPage';
import { PersonalTasksPage } from '@/pages/tasks-pages/PersonalTasksPage';
import { setCenterStorageScope } from '@/runtime/center-storage';
import { useThemeStore } from '@/stores/theme';

// Only the data providers are fixtures. Keep real routing, portal owners and editors.
timelineApi.getViewport = async ({ scale, start, end }) => ({
  coverage: 'complete', viewport: { scale, start, end, focus: 'self' },
  summary: { event_count: 0, cluster_count: 0, dominant_modes: [] },
  overview: { title: '', summary: '', key_takeaways: [], confidence: 1 },
  state_summary: { mood_label: '', stress_label: '', engagement_label: '', notable_changes: [] },
  state_bands: [], state_markers: [], source_mix: [], theme_cards: [], clusters: [], reflections: [], raw_events: [],
});
timelineApi.getMoodCalendar = async month => ({ month, days: [] });
timelineApi.getStandout = async () => ({ month: null, items: [] });
manualEntriesApi.list = async () => [];
personalTasksApi.list = async () => ({ items: [], total: 0, next_offset: null, counts: {} });

const embeddings = { pending: 0, worker_running: false, vector_enabled: false, async_embeddings: false };
memoryApi.getDashboard = async () => ({
  statistics: {
    l0: { active_sessions: 0, total_attention_items: 0 }, l1: { event_count: 0 },
    l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 },
    l4: { skill_count: 0, open_circuit_breakers: 0 },
  },
  source_counts: [], attention: { pending_assertions: 0, open_circuit_breakers: 0 },
  processing_backlog: {
    l2: { extract_pending: 0, reconcile_pending: 0, snapshot_pending: 0,
      projection_pending: 0, projection_claimed: 0, projection_failed: 0 },
    l1_embeddings: embeddings, l3_embeddings: embeddings, l4_embeddings: embeddings,
    post_turn: null, total_pending: 0, all_idle: true,
  },
  deltas: { today: { stored_records: 0, l1_events: 0, l2_assertions: 0, l3_summaries: 0, disk_usage_bytes: null } },
  pending_assertions: { items: [], total: 0, limit: 8, offset: 0 },
});
memoryApi.getSourceRecords = async () => ({ items: [], partial: false, next_cursor: null });
sourcesApi.getTodaySummary = async () => ({ date: '2026-12-19', weekday: 6, sources: [] });
sourcesApi.getStatus = async () => ({ sources: [{
  source_name: 'chrome_history', contribution_id: 'chrome_history', plugin_id: 'chrome-history',
  connection_id: 'sample', connection_display_name: 'Sample', connection_revision: 1,
  display_name: 'Chrome', description: 'Browsing history', fields: [], current_settings: {},
  enabled: true, status: 'ready', sync_mode: 'interval', sync_interval_minutes: 30, storage_mode: 'local',
  fetch_page_content: false, edge_whitelist: [], supports_pull_sync: true,
  backfill_scopes: ['last_7_days', 'last_30_days', 'custom', 'full'],
}] });

setCenterStorageScope('picker-test', '1');
useThemeStore.getState().setMode('system', { persist: false });
const path = location.search === '?source' ? '/memory/sources/chrome_history?connection=sample'
  : location.search === '?tasks' ? '/tasks/personal' : '/timeline';
createRoot(document.getElementById('root')!).render(
  <MemoryRouter initialEntries={[path]}>
    <AppTitleBar />
    <Routes>
      <Route path="/timeline" element={<TimelinePage />} />
      <Route path="/tasks/personal" element={<PersonalTasksPage />} />
      <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
    </Routes>
  </MemoryRouter>,
);

import { createRoot } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router';
import '@/index.css';
import '@/i18n';
import { manualEntriesApi } from '@/api/modules/manualEntries';
import { personalTasksApi } from '@/api/modules/personalTasks';
import { sourcesApi } from '@/api/modules/sources';
import { timelineApi } from '@/api/modules/timeline';
import { AppTitleBar } from '@/components/layout/AppTitleBar';
import { TimelinePage } from '@/pages/Timeline';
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
sourcesApi.getStatus = async () => ({ sources: [] });
personalTasksApi.list = async () => ({ items: [], total: 0, next_offset: null, counts: {} });

setCenterStorageScope('picker-test', '1');
useThemeStore.getState().setMode('system', { persist: false });
const path = location.search === '?tasks' ? '/tasks/personal' : '/timeline';
createRoot(document.getElementById('root')!).render(
  <MemoryRouter initialEntries={[path]}>
    <AppTitleBar />
    <Routes>
      <Route path="/timeline" element={<TimelinePage />} />
      <Route path="/tasks/personal" element={<PersonalTasksPage />} />
    </Routes>
  </MemoryRouter>,
);

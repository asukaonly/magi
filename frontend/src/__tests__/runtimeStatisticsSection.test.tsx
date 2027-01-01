import type { ReactNode } from 'react';
import { render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { RuntimeStatisticsSection } from '@/components/settings/RuntimeStatisticsSection';
import { metricsApi } from '@/api/modules/metrics';

const capturedLines: Array<{ dataKey?: string; stroke?: string }> = [];

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/api/modules/metrics', () => ({ metricsApi: { getRuntimeOverview: vi.fn() } }));
vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  LineChart: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  Line: (props: { dataKey?: string; stroke?: string }) => {
    capturedLines.push({ dataKey: props.dataKey, stroke: props.stroke });
    return null;
  },
  CartesianGrid: () => null,
  Tooltip: () => null,
  XAxis: () => null,
  YAxis: () => null,
}));

beforeEach(() => {
  vi.clearAllMocks();
  capturedLines.length = 0;
});

it('shows unavailable owner data while retaining native metrics', async () => {
  vi.mocked(metricsApi.getRuntimeOverview).mockResolvedValue({ success: true, message: '', data: {
    captured_at_ms: 1000, system: { cpu_percent: 12, memory_percent: 34, memory_used_gb: 2, memory_total_gb: 8 },
    runtime: { status: 'degraded', runtime_ready: false, runtime_status: 'disconnected', pending_commands: null },
    model_execution: null, memory: null, scheduler: null,
  } });
  render(<RuntimeStatisticsSection />);
  expect(await screen.findByText('12%')).toBeInTheDocument();
  expect(screen.getAllByText('settings.statistics.shared.unavailable').length).toBeGreaterThan(5);
  expect(screen.queryByText('settings.statistics.runtime.health.queueHealthy')).not.toBeInTheDocument();
});

it('renders distinct chart series colors, an inline legend, and a single health summary note', async () => {
  vi.mocked(metricsApi.getRuntimeOverview).mockResolvedValue({ success: true, message: '', data: {
    captured_at_ms: 1000,
    system: { cpu_percent: 25, memory_percent: 58, memory_used_gb: 9.3, memory_total_gb: 16 },
    runtime: { status: 'ready', runtime_ready: true, runtime_status: 'ready', pending_commands: 0, queue_backlog_healthy: true },
    model_execution: { ttft_available: true, avg_ttft_ms: 420, core_model_success_rate_available: true, core_model_success_rate: 99 },
    memory: {
      total_pending: 0,
      l2: { is_running: true, extract_pending: 0, reconcile_pending: 0, snapshot_pending: 0, total_pending: 0 },
      embeddings: {
        total_pending: 0,
        l1: { pending: 0, worker_running: true, vector_enabled: true, async_embeddings: true },
        l3: { pending: 0, worker_running: true, vector_enabled: true, async_embeddings: true },
        l4: { pending: 0, worker_running: true, vector_enabled: true, async_embeddings: true },
      },
    },
    scheduler: { enabled_schedule_count: 3, running_target_count: 1, errored_target_count: 0, upcoming_target_count: 2, recent_targets: [] },
  } });
  render(<RuntimeStatisticsSection />);

  expect(await screen.findByText('25%')).toBeInTheDocument();

  const strokes = capturedLines.map((line) => line.stroke);
  expect(strokes).toHaveLength(3);
  expect(new Set(strokes).size).toBe(3);
  expect(strokes).not.toContain('hsl(var(--accent))');

  const legend = screen.getByTestId('runtime-trend-legend');
  expect(within(legend).getByText('settings.statistics.runtime.cards.cpu')).toBeInTheDocument();
  expect(within(legend).getByText('settings.statistics.runtime.cards.memory')).toBeInTheDocument();
  expect(within(legend).getByText('settings.statistics.runtime.cards.ttft')).toBeInTheDocument();

  expect(screen.getAllByText('settings.statistics.runtime.health.queueHealthy')).toHaveLength(1);
});

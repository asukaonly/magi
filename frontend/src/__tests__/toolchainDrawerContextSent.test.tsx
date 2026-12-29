import { chatTrace } from '@/test/trace';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ToolchainDrawer from '@/components/chat/ToolchainDrawer';
import { normalizeTraceSnapshot } from '@/domain/chat/state';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: Record<string, unknown>) => {
      if (!opts) return key;
      return Object.entries(opts).reduce(
        (acc, [k, v]) => `${acc} ${k}=${String(v)}`,
        key,
      );
    },
    i18n: { language: 'en' },
  }),
}));

describe('P1-D2 ToolchainDrawer Context Sent panel', () => {
  it('renders a collapsible Context Sent panel showing provider, redaction, brief, memory, and sections', () => {
    const result = chatTrace();
    const snapshot = normalizeTraceSnapshot({
      ...result,
      trace: {
        ...result.trace,
        context_sent: {
          provider: 'anthropic',
          model: 'claude-sonnet-4-6',
          is_local_provider: false,
          redacted: true,
          excluded_local_only_count: 2,
          recent_life_brief_items: ['Browsing: Rust Async Book [chrome_history | evt-1]'],
          recalled_memory_items: ['Prefers concise TypeScript replies'],
          system_prompt_sections: [
            {
              title: 'System Definition',
              preview: 'Be grounded and truthful.',
              char_count: 25,
            },
          ],
          working_context_sections: [
            {
              title: 'Recent Authorized Activity (Background Only)',
              preview: '- Browsing: Rust Async Book',
              char_count: 27,
            },
          ],
          message_count: 2,
          captured_at: 1_760_000_000,
        },
      },
    });

    expect(snapshot?.contextSent?.provider).toBe('anthropic');
    expect(snapshot?.contextSent?.redacted).toBe(true);

    render(
      <ToolchainDrawer
        open={true}
        onOpenChange={() => {}}
        loading={false}
        snapshot={snapshot}
        title="Call Trace"
        subtitle="Trace subtitle"
      />,
    );

    const toggleButton = screen.getByRole('button', { name: /chat\.trace\.contextSent\.title/i });
    expect(toggleButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByText('anthropic / claude-sonnet-4-6')).toBeInTheDocument();
    expect(screen.getByText('chat.trace.contextSent.cloudProvider')).toBeInTheDocument();
    expect(screen.getByText('chat.trace.contextSent.redactedBadge')).toBeInTheDocument();
    expect(screen.getByText(/chat\.trace\.contextSent\.excludedCount count=2/)).toBeInTheDocument();
    expect(screen.queryByText(/Rust Async Book/)).not.toBeInTheDocument();

    fireEvent.click(toggleButton);
    expect(toggleButton).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getAllByText(/Rust Async Book/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Prefers concise TypeScript replies/)).toBeInTheDocument();
    expect(screen.getByText('System Definition')).toBeInTheDocument();
    expect(screen.getByText('Recent Authorized Activity (Background Only)')).toBeInTheDocument();
  });
});


describe('execution tree display', () => {
  const show = (nodes: Array<{ kind: string; status: string; label: string }>) => {
    const response = chatTrace();
    const root = response.trace.root;
    const children = nodes.map((node, index) => ({ ...root, ...node, id: String(index), children: [] }));
    const snapshot = normalizeTraceSnapshot({
      ...response,
      trace: { ...response.trace, root: { ...root, children } },
    });
    render(<ToolchainDrawer open onOpenChange={() => {}} loading={false} snapshot={snapshot}
      title="Call Trace" subtitle="Trace subtitle" />);
  };

  it('keeps a recorded plan where its owner put it', () => {
    show([{ kind: 'planning', label: 'Original plan', status: 'partial' }]);
    expect(screen.getByRole('button', { name: /Original plan.*statusPartial/ })).toBeInTheDocument();
  });

  it('keeps iterations and actual dispatch outcomes in order without adding a planning step', () => {
    show([
      { kind: 'iteration', label: 'Observed step', status: 'partial' },
      { kind: 'dispatch', label: 'Observed dispatch', status: 'uncertain' },
      { kind: 'response', label: 'Accepted reply', status: 'completed' },
    ]);
    const rows = screen.getAllByRole('button', { name: /Observed step|Observed dispatch|Accepted reply/ });
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent('chat.trace.statusPartial');
    expect(rows[1]).toHaveTextContent('chat.trace.statusUncertain');
    expect(rows[2]).toHaveTextContent('chat.trace.statusCompleted');
    expect(screen.queryByText('chat.trace.kindPlanning')).not.toBeInTheDocument();
  });

  it('does not advertise running work on pending or unknown observations', () => {
    show([
      { kind: 'attempt', label: 'Waiting', status: 'pending' },
      { kind: 'attempt', label: 'No receipt', status: 'unrecognized' },
    ]);
    expect(screen.getByRole('button', { name: /Waiting.*statusPending/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /No receipt.*statusUnknown/ })).toBeInTheDocument();
    expect(screen.queryByText('chat.trace.statusRunning')).not.toBeInTheDocument();
  });
});

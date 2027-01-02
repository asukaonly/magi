import i18n from '@/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { useChatShellStore, useConversationStore } from '@/stores';
import { isMacPlatform } from '@/lib/platform';
import { AppTitleBar } from '@/components/layout/AppTitleBar';
import { getCompactWorkspaceLabel } from '@/components/layout/ChatWorkspacePicker';

vi.mock('@/hooks/useDeveloperMode', () => ({ useDeveloperMode: () => true }));

vi.mock('@/lib/platform', () => ({
  isMacPlatform: vi.fn(() => true),
}));

vi.mock('@/components/layout/DesktopTitleBar', () => ({
  DesktopTitleBar: ({ children }: { children?: ReactNode }) => (
    <div data-testid="desktop-title-bar">{children}</div>
  ),
}));

vi.mock('@/components/layout/NotificationBell', () => ({
  NotificationBell: () => <button type="button">Notifications</button>,
}));

const renderBar = (path = '/') => render(<MemoryRouter initialEntries={[path]}><AppTitleBar /></MemoryRouter>);

describe('AppTitleBar', () => {
  it('does not repeat the active connection name in the window chrome', () => {
    renderBar();

    expect(screen.getByTestId('desktop-title-bar')).toBeInTheDocument();
    expect(screen.queryByText(i18n.t('connections.local', { ns: 'app' }))).not.toBeInTheDocument();
  });

  it.each([true, false])('toggles the same sidebar from the title bar and platform shortcut (mac=%s)', (mac) => {
    vi.mocked(isMacPlatform).mockReturnValue(mac);
    useChatShellStore.setState({ sidebarCollapsed: false });
    renderBar();
    const toggle = screen.getByRole('button', { name: i18n.t('shell.hideSidebar', { ns: 'app' }) });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.keyDown(window, { code: 'Backslash', metaKey: mac, ctrlKey: !mac });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    fireEvent.keyDown(window, { code: 'Backslash' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
  });

  it.each([
    ['/timeline/experiences/day-one', '/timeline/experiences'],
    ['/timeline/drafts/a', '/timeline/experiences'],
    ['/memory/stories', '/memory/stories'],
    ['/tasks/personal?item=task-one', '/tasks/personal'],
  ])('keeps module navigation in the title bar for %s with the sidebar hidden', (route, destination) => {
    useChatShellStore.setState({ sidebarCollapsed: true });
    renderBar(route);
    const nav = screen.getByRole('navigation');
    expect(screen.getByTestId('desktop-title-bar')).toContainElement(nav);
    expect(nav.querySelector('a[aria-current="page"]')).toHaveAttribute('href', destination);
  });

  it.each([
    ['/timeline/experiences', 'timeline.curate.title'],
    ['/memory/stories', 'memory.nav.memories'],
    ['/tasks/personal', 'shell.tasks.personal'],
  ])('shows a quiet module page title in the title bar for %s while the sidebar is open', (route, labelKey) => {
    useChatShellStore.setState({ sidebarCollapsed: false });
    renderBar(route);
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.getByTestId('module-titlebar-title')).toHaveTextContent(i18n.t(labelKey, { ns: 'app' }));
  });

  it('retains the focused timeline link when calendar controls disappear and uses the same selected colors', () => {
    useChatShellStore.setState({ sidebarCollapsed: true });
    renderBar('/timeline');
    const [calendar, experiences] = screen.getAllByRole('link');
    const active = screen.getByRole('button', { name: i18n.t('timeline.scale.day', { ns: 'app' }) });
    for (const element of [calendar, active]) {
      expect(element).toHaveClass('bg-[hsl(var(--sidebar-active)/0.68)]', 'text-[hsl(var(--sidebar-active-foreground))]', 'focus-visible:ring-2');
      expect(element.className).not.toContain('hover:');
    }
    experiences.focus();
    fireEvent.click(experiences);
    expect(experiences).toHaveFocus();
    expect(experiences).toHaveAttribute('aria-current', 'page');
    expect(experiences.className).not.toContain('hover:');
    expect(calendar.className).toContain('hover:');
    expect(active).not.toBeInTheDocument();
    fireEvent.click(calendar);
    expect(calendar).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: i18n.t('timeline.scale.day', { ns: 'app' }) })).toHaveAttribute('aria-pressed', 'true');
  });

  it('keeps the selected local day when changing the hour', () => {
    const original = useChatShellStore.getState().timelinePanel;
    const select = vi.fn();
    useChatShellStore.getState().setTimelinePanel({
      scale: 'hour', viewportStart: new Date(2026, 2, 15, 9).getTime() / 1000,
      dateLabel: 'March 15 at 9', onSelectFromDateInput: select,
    });
    const bar = renderBar('/timeline');
    try {
      fireEvent.click(screen.getByRole('button', { name: 'March 15 at 9' }));
      expect(screen.getByRole('dialog')).toHaveClass('timeline-reading-surface', 'magi-floating');
      fireEvent.click(screen.getByRole('button', { name: '07', pressed: false }));
      expect(select).toHaveBeenCalledWith('2026-03-15T07:00');
    } finally {
      bar.unmount();
      useChatShellStore.setState({ timelinePanel: original });
    }
  });

  it('hides default managed chat-workspace paths and compacts custom project paths to basename', () => {
    expect(getCompactWorkspaceLabel(null)).toBeNull();
    expect(getCompactWorkspaceLabel('')).toBeNull();
    expect(getCompactWorkspaceLabel('/Users/asuka/.magi/chat-workspace')).toBeNull();
    expect(getCompactWorkspaceLabel('~/.magi/chat-workspace/')).toBeNull();
    expect(getCompactWorkspaceLabel('C:\\Users\\asuka\\.magi\\chat-workspace')).toBeNull();
    expect(getCompactWorkspaceLabel('/Users/asuka/code/magi')).toBe('magi');
    expect(getCompactWorkspaceLabel('C:\\Projects\\my-app\\')).toBe('my-app');
  });

  it('shows the active conversation title in the chat title bar when present', () => {
    useConversationStore.setState({
      currentSessionId: 'session-1',
      orderedSessionIds: ['session-1'],
      sessionsById: {
        'session-1': {
          session_id: 'session-1',
          title: 'Morning notes',
          last_user_message_preview: 'Remind me in 5 minutes',
          last_message_preview: '',
          last_timestamp: 10,
          message_count: 1,
        },
      },
    });
    const view = renderBar('/chat');
    try {
      expect(screen.getByTestId('chat-titlebar-session-title')).toHaveTextContent('Remind me in 5 minutes');
    } finally {
      view.unmount();
      useConversationStore.getState().reset();
    }
  });
});

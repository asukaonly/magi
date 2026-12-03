import i18n from '@/i18n';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { useChatShellStore } from '@/stores';
import { isMacPlatform } from '@/lib/platform';
import { AppTitleBar } from '@/components/layout/AppTitleBar';
import { getCompactWorkspaceLabel } from '@/components/layout/ChatWorkspacePicker';

vi.mock('react-router', () => ({
  useLocation: () => ({ pathname: '/' }),
}));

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

describe('AppTitleBar', () => {
  it('does not repeat the active connection name in the window chrome', () => {
    render(<AppTitleBar />);

    expect(screen.getByTestId('desktop-title-bar')).toBeInTheDocument();
    expect(screen.queryByText(i18n.t('connections.local', { ns: 'app' }))).not.toBeInTheDocument();
  });

  it.each([true, false])('toggles the same sidebar from the title bar and platform shortcut (mac=%s)', (mac) => {
    vi.mocked(isMacPlatform).mockReturnValue(mac);
    useChatShellStore.setState({ sidebarCollapsed: false });
    render(<AppTitleBar />);
    const toggle = screen.getByRole('button', { name: i18n.t('shell.hideSidebar', { ns: 'app' }) });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.keyDown(window, { code: 'Backslash', metaKey: mac, ctrlKey: !mac });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    fireEvent.keyDown(window, { code: 'Backslash' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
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
});

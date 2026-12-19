import { render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const toasterPropsRef = vi.hoisted(() => ({
  current: null as null | { theme: string; style?: Record<string, string> },
}));

vi.mock('sonner', () => ({
  Toaster: (props: NonNullable<typeof toasterPropsRef.current>) => {
    toasterPropsRef.current = props;
    return <div data-testid="app-toaster" />;
  },
}));

import { AppToaster } from '@/components/ui/sonner';

describe('AppToaster', () => {
  it('uses semantic foreground and opaque background pairs through theme previews', () => {
    const { rerender } = render(<AppToaster theme="light" />);
    for (const theme of ['light', 'dark', 'light'] as const) {
      rerender(<AppToaster theme={theme} />);
      expect(toasterPropsRef.current?.theme).toBe(theme);
      for (const status of ['error', 'warning', 'success']) {
        expect(toasterPropsRef.current?.style?.[`--${status}-bg`]).toBe(`hsl(var(--status-${status}-bg))`);
        expect(toasterPropsRef.current?.style?.[`--${status}-text`]).toBe(`hsl(var(--status-${status}))`);
      }
    }
  });
});

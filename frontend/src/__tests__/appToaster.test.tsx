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
  it('uses an opaque background for success toasts', () => {
    render(<AppToaster theme="light" />);

    expect(toasterPropsRef.current?.style?.['--success-bg']).toBe(
      'hsl(var(--settings-shell-elevated))',
    );
  });

  it('previews dark notifications and removes their overrides when light is restored', () => {
    const { rerender } = render(<AppToaster theme="dark" />);
    expect(toasterPropsRef.current?.theme).toBe('dark');
    for (const status of ['error', 'warning', 'success']) {
      expect(toasterPropsRef.current?.style?.[`--${status}-bg`]).toBe(`hsl(var(--status-${status}-bg))`);
      expect(toasterPropsRef.current?.style?.[`--${status}-text`]).toBe(`hsl(var(--status-${status}))`);
    }
    rerender(<AppToaster theme="light" />);
    expect(toasterPropsRef.current?.theme).toBe('light');
    expect(toasterPropsRef.current?.style?.['--error-bg']).toBeUndefined();
    expect(toasterPropsRef.current?.style?.['--warning-bg']).toBeUndefined();
  });
});

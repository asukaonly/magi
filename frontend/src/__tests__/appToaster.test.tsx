import { render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const toasterPropsRef = vi.hoisted(() => ({
  current: null as null | {
    theme: string;
    richColors?: boolean;
    offset?: { top?: number; right?: number };
    style?: Record<string, string>;
  },
}));

vi.mock('sonner', () => ({
  Toaster: (props: NonNullable<typeof toasterPropsRef.current>) => {
    toasterPropsRef.current = props;
    return <div data-testid="app-toaster" />;
  },
}));

import { AppToaster } from '@/components/ui/sonner';

describe('AppToaster', () => {
  it('uses unified theme card surfaces and clears the title bar through theme previews', () => {
    const { rerender } = render(<AppToaster theme="light" />);
    for (const theme of ['light', 'dark', 'light'] as const) {
      rerender(<AppToaster theme={theme} />);
      expect(toasterPropsRef.current?.theme).toBe(theme);
      expect(toasterPropsRef.current?.richColors).toBeUndefined();
      expect(toasterPropsRef.current?.offset).toEqual({ top: 44, right: 16 });
      for (const status of ['normal', 'info', 'error', 'warning', 'success']) {
        expect(toasterPropsRef.current?.style?.[`--${status}-bg`]).toBe('hsl(var(--card))');
        expect(toasterPropsRef.current?.style?.[`--${status}-text`]).toBe('hsl(var(--card-foreground))');
      }
    }
  });
});

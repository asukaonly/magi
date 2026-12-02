import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
  localStorage.removeItem('magi-theme-mode');
  document.documentElement.className = '';
});

it.each([null, 'apricot', 'mist', 'matcha', 'persimmon'])(
  'defaults to light when the stored mode is %s',
  async (storedMode) => {
    if (storedMode !== null) localStorage.setItem('magi-theme-mode', storedMode);
    const { useThemeStore, THEME_MODE_OPTIONS } = await import('@/stores/theme');

    expect(THEME_MODE_OPTIONS).toEqual(['system', 'light', 'dark']);
    expect(useThemeStore.getState()).toMatchObject({ mode: 'light', resolvedTheme: 'light' });
    expect(document.documentElement.className).toBe('light');
  },
);

it('follows device appearance changes only while system mode is selected', async () => {
  const mediaQuery = Object.assign(new EventTarget(), { matches: true });
  vi.stubGlobal('matchMedia', () => mediaQuery);
  localStorage.setItem('magi-theme-mode', 'system');
  const { useThemeStore } = await import('@/stores/theme');

  expect(useThemeStore.getState()).toMatchObject({ mode: 'system', resolvedTheme: 'dark' });
  expect(document.documentElement.className).toBe('dark');

  mediaQuery.matches = false;
  mediaQuery.dispatchEvent(Object.assign(new Event('change'), { matches: false }));
  expect(useThemeStore.getState()).toMatchObject({ mode: 'system', resolvedTheme: 'light' });
  expect(document.documentElement.className).toBe('light');
  expect(localStorage.getItem('magi-theme-mode')).toBe('system');

  useThemeStore.getState().setMode('dark');
  mediaQuery.dispatchEvent(Object.assign(new Event('change'), { matches: false }));
  expect(useThemeStore.getState()).toMatchObject({ mode: 'dark', resolvedTheme: 'dark' });
  expect(document.documentElement.className).toBe('dark');
  expect(localStorage.getItem('magi-theme-mode')).toBe('dark');
});

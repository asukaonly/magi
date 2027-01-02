import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
  localStorage.removeItem('magi-theme-mode');
  localStorage.removeItem('magi-theme-style');
  document.documentElement.className = '';
  delete document.documentElement.dataset.themeStyle;
});

it.each([null, 'apricot', 'mist', 'matcha', 'persimmon'])(
  'defaults to light when the stored mode is %s',
  async (storedMode) => {
    if (storedMode !== null) localStorage.setItem('magi-theme-mode', storedMode);
    const { useThemeStore, THEME_MODE_OPTIONS, THEME_STYLE_OPTIONS } = await import('@/stores/theme');

    expect(THEME_MODE_OPTIONS).toEqual(['system', 'light', 'dark']);
    expect(THEME_STYLE_OPTIONS).toEqual(['warm', 'native']);
    expect(useThemeStore.getState()).toMatchObject({ mode: 'light', style: 'warm', resolvedTheme: 'light' });
    expect(document.documentElement.className).toBe('light');
    expect(document.documentElement.dataset.themeStyle).toBe('warm');
  },
);

it('switches and persists visual theme style independently of light/dark class', async () => {
  localStorage.setItem('magi-theme-style', 'native');
  const { useThemeStore } = await import('@/stores/theme');

  expect(useThemeStore.getState()).toMatchObject({ mode: 'light', style: 'native', resolvedTheme: 'light' });
  expect(document.documentElement.className).toBe('light');
  expect(document.documentElement.dataset.themeStyle).toBe('native');

  useThemeStore.getState().setStyle('warm', { persist: false });
  expect(document.documentElement.dataset.themeStyle).toBe('warm');
  expect(localStorage.getItem('magi-theme-style')).toBe('native');

  useThemeStore.getState().setStyle('warm');
  expect(localStorage.getItem('magi-theme-style')).toBe('warm');
  expect(document.documentElement.className).toBe('light');
});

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

it('never matches light theme token rules while dark native mode is active', () => {
  const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf8');
  const lightChatSurfaceBlocks = [...css.matchAll(/([^{}]+)\{[^{}]*--chat-surface:\s*(?:0 0% 100%|40 33% 98\.2%)[^{}]*\}/g)];
  expect(lightChatSurfaceBlocks.length).toBeGreaterThanOrEqual(2);

  document.documentElement.className = 'dark';
  document.documentElement.dataset.themeStyle = 'native';

  for (const [, rawSelector] of lightChatSurfaceBlocks) {
    const selectors = rawSelector.split(',').map((s) => s.trim()).filter(Boolean);
    for (const selector of selectors) {
      expect(document.documentElement.matches(selector), `Light rule "${selector}" leaked into dark native mode`).toBe(false);
    }
  }

  document.documentElement.className = 'light';
  document.documentElement.dataset.themeStyle = 'native';
  const matchesLightNative = lightChatSurfaceBlocks.some(([, rawSelector]) =>
    rawSelector.split(',').map((s) => s.trim()).filter(Boolean).some((selector) =>
      selector.includes('native') && document.documentElement.matches(selector),
    ),
  );
  expect(matchesLightNative).toBe(true);
});

it('keeps timeline reading surfaces on the active theme primary color instead of black ink', () => {
  const css = readFileSync(resolve(process.cwd(), 'src/index.css'), 'utf8');
  const timelineBlocks = [...css.matchAll(/([^{}]*timeline-reading-surface[^{}]*)\{([^{}]*)\}/g)];
  expect(timelineBlocks.length).toBeGreaterThan(0);
  for (const [, selector, body] of timelineBlocks) {
    expect(body, `Surface rule "${selector.trim()}" must not override --primary`).not.toMatch(/--primary\s*:/);
  }
});

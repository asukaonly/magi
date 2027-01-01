import { create } from 'zustand';
import { syncWindowCaptionColor } from '@/runtime/desktop';

export const THEME_MODE_OPTIONS = ['system', 'light', 'dark'] as const;
export const THEME_STYLE_OPTIONS = ['warm', 'native'] as const;

export type ThemeMode = typeof THEME_MODE_OPTIONS[number];
export type ThemeStyle = typeof THEME_STYLE_OPTIONS[number];
export type ResolvedTheme = 'dark' | 'light';

export interface ThemeState {
  mode: ThemeMode;
  style: ThemeStyle;
  resolvedTheme: ResolvedTheme;
  setMode: (mode: ThemeMode, options?: { persist?: boolean }) => void;
  setStyle: (style: ThemeStyle, options?: { persist?: boolean }) => void;
}

const STORAGE_KEY = 'magi-theme-mode';
const STYLE_STORAGE_KEY = 'magi-theme-style';

const isThemeMode = (value: string | null): value is ThemeMode => (
  THEME_MODE_OPTIONS.some((mode) => mode === value)
);

const isThemeStyle = (value: string | null): value is ThemeStyle => (
  THEME_STYLE_OPTIONS.some((style) => style === value)
);

const safeGetItem = (key: string): string | null => {
  try {
    if (typeof window === 'undefined' || !window.localStorage) {
      return null;
    }
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
};

const safeSetItem = (key: string, value: string): void => {
  try {
    if (typeof window === 'undefined' || !window.localStorage) {
      return;
    }
    window.localStorage.setItem(key, value);
  } catch {
    // ignore storage failures
  }
};

const getSystemTheme = (): ResolvedTheme => {
  if (typeof window === 'undefined' || !window.matchMedia) {
    return 'light';
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
};

const resolveTheme = (mode: ThemeMode): ResolvedTheme => {
  if (mode === 'system') {
    return getSystemTheme();
  }
  return mode;
};

const syncDesktopCaptionColor = (): void => {
  if (typeof window === 'undefined') {
    return;
  }
  // runtime/desktop is already statically imported from main.tsx, so the
  // previous dynamic import bought nothing but a Vite/Rolldown warning
  // about ineffective dynamic import. `syncWindowCaptionColor` itself
  // no-ops cleanly when not running under Tauri.
  try {
    void syncWindowCaptionColor();
  } catch {
    // desktop runtime unavailable (web build) — swallow silently
  }
};

const applyTheme = (resolvedTheme: ResolvedTheme, style?: ThemeStyle): void => {
  if (typeof document === 'undefined') {
    return;
  }
  const root = document.documentElement;
  root.classList.remove('light', 'dark');
  root.classList.add(resolvedTheme);
  if (style) {
    root.dataset.themeStyle = style;
  }

  syncDesktopCaptionColor();
};

export const initializeTheme = (): { mode: ThemeMode; style: ThemeStyle; resolvedTheme: ResolvedTheme } => {
  const storedMode = safeGetItem(STORAGE_KEY);
  const mode: ThemeMode = isThemeMode(storedMode) ? storedMode : 'light';
  const storedStyle = safeGetItem(STYLE_STORAGE_KEY);
  const style: ThemeStyle = isThemeStyle(storedStyle) ? storedStyle : 'warm';
  const resolvedTheme = resolveTheme(mode);

  if (typeof window !== 'undefined') {
    applyTheme(resolvedTheme, style);
  }

  return { mode, style, resolvedTheme };
};

export const useThemeStore = create<ThemeState>((set, get) => {
  const initialTheme = initializeTheme();

  return {
    mode: initialTheme.mode,
    style: initialTheme.style,
    resolvedTheme: initialTheme.resolvedTheme,
    setMode: (mode, options) => {
      const resolved = resolveTheme(mode);
      if (options?.persist !== false) {
        safeSetItem(STORAGE_KEY, mode);
      }
      applyTheme(resolved, get().style);
      set({ mode, resolvedTheme: resolved });
    },
    setStyle: (style, options) => {
      if (options?.persist !== false) {
        safeSetItem(STYLE_STORAGE_KEY, style);
      }
      applyTheme(get().resolvedTheme, style);
      set({ style });
    },
  };
});

// Listen for system theme changes.
//
// This runs at module evaluation time, so any path that re-imports this
// module (Vite HMR in dev, accidental dual-import in prod) would stack
// duplicate listeners and leak memory + double-apply themes. We guard
// with a module-scoped flag and stash the listener on `window` so an
// HMR cycle can dispose the previous one before binding a new one.
declare global {
  interface Window {
    __magiThemeMediaQuery?: MediaQueryList;
    __magiThemeMediaListener?: (event: MediaQueryListEvent) => void;
  }
}

if (typeof window !== 'undefined' && window.matchMedia) {
  const previousQuery = window.__magiThemeMediaQuery;
  const previousListener = window.__magiThemeMediaListener;
  if (previousQuery && previousListener) {
    previousQuery.removeEventListener('change', previousListener);
  }

  const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
  const listener = (event: MediaQueryListEvent) => {
    const state = useThemeStore.getState();
    if (state.mode === 'system') {
      const resolved = event.matches ? 'dark' : 'light';
      applyTheme(resolved);
      useThemeStore.setState({ resolvedTheme: resolved });
    }
  };
  mediaQuery.addEventListener('change', listener);
  window.__magiThemeMediaQuery = mediaQuery;
  window.__magiThemeMediaListener = listener;
}

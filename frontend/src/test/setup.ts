import { afterEach } from 'vitest';
import '@testing-library/jest-dom';

Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
});

afterEach(async () => {
  const { clearSystemConfigCache } = await import('@/runtime/config-read-cache');
  clearSystemConfigCache();
  const { clearCenterSnapshots } = await import('@/runtime/center-snapshots');
  clearCenterSnapshots();
});

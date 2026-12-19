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

// Radix uses these browser APIs to focus options and manage pointer capture.
// jsdom has neither a layout engine nor pointer capture.
HTMLElement.prototype.scrollIntoView ??= () => {};
HTMLElement.prototype.hasPointerCapture ??= () => false;
HTMLElement.prototype.setPointerCapture ??= () => {};
HTMLElement.prototype.releasePointerCapture ??= () => {};

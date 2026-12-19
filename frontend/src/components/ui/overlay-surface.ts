import { createContext, useContext } from 'react';

export type OverlaySurface = 'timeline-reading-surface' | 'memory-theme-surface'
  | 'settings-theme-surface' | 'trace-theme-surface';

// React context follows portals to the document body without changing the clipping boundary.
const SurfaceContext = createContext<OverlaySurface | undefined>(undefined);
export const OverlaySurfaceProvider = SurfaceContext.Provider;

export function useOverlaySurface(surface?: OverlaySurface) {
  const inherited = useContext(SurfaceContext);
  return surface ?? inherited;
}

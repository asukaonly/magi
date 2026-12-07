const resetListeners = new Set<() => void>();
export function subscribeBrowserContentReset(listener: () => void): () => void {
  resetListeners.add(listener);
  return () => { resetListeners.delete(listener); };
}

let browserContentGeneration = 0;

export type BrowserContentGeneration = number;

export const captureBrowserContentGeneration = (): BrowserContentGeneration => (
  browserContentGeneration
);

export const isBrowserContentGenerationCurrent = (
  generation: BrowserContentGeneration,
): boolean => generation === browserContentGeneration;

export const advanceBrowserContentGeneration = (): BrowserContentGeneration => {
  browserContentGeneration += 1;
  resetListeners.forEach(listener => listener());
  return browserContentGeneration;
};

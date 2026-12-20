// Originals never change within a visit. Reset and close discard the entire visit cache.
export const evidenceKey = (ids: readonly string[]) => ['demo', 'evidence', ids] as const;

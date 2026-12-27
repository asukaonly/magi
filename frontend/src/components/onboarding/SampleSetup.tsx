import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';

// The only handoff is whether the reader has seen the sample in this setup.
// Never put an edition, identity, visit decision or credential in this context.
const SampleSetup = createContext<{ seen: boolean; markSeen: () => void } | null>(null);

export function SampleSetupScope({ children, initialSeen = false }: { children: ReactNode; initialSeen?: boolean }) {
  const [seen, setSeen] = useState(initialSeen);
  const markSeen = useCallback(() => setSeen(true), []);
  const value = useMemo(() => ({ seen, markSeen }), [seen, markSeen]);
  return <SampleSetup.Provider value={value}>{children}</SampleSetup.Provider>;
}

export function useSampleSetup() {
  return useContext(SampleSetup);
}

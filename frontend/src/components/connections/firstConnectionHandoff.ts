import { createContext, useContext, useLayoutEffect } from 'react';

/** The device wizard stays visible across redirects and lazy route loading. */
export const FirstConnectionHandoff = createContext<(() => void) | null>(null);

export function useFirstPageReady(ready: boolean) {
  const finish = useContext(FirstConnectionHandoff);
  useLayoutEffect(() => {
    if (ready) finish?.();
  }, [finish, ready]);
}

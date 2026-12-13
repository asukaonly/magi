import { useCallback, useEffect, useRef } from 'react';
import { useBeforeUnload, useBlocker } from 'react-router';

/** Keep Back and global navigation subject to the same save rules as page actions. */
export function useEditorNavigation(shouldBlock: () => boolean, leave: () => boolean | Promise<boolean>) {
  const current = useRef({shouldBlock, leave});
  current.current = {shouldBlock, leave};
  const blocker = useBlocker(useCallback(() => current.current.shouldBlock(), []));
  useBeforeUnload(useCallback((event) => {
    if (!current.current.shouldBlock()) return;
    event.preventDefault();
    event.returnValue = true;
  }, []));
  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    let active = true;
    void Promise.resolve(current.current.leave()).then(
      proceed => {
        if (!active) return;
        if (proceed) blocker.proceed();
        else blocker.reset();
      },
      () => { if (active) blocker.reset(); },
    );
    return () => {active = false;};
  }, [blocker]);
}

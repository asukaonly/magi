import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useChatShellStore } from '@/stores';
import { registerDesktopOpenSettingsHandler } from '@/runtime/desktop';
const SettingsCenterDialog = lazy(() => import('./SettingsCenterDialog'));

const ShellOverlays = () => {
  const [idle, setIdle] = useState(false);
  useEffect(() => {
    if ('requestIdleCallback' in window) {
      const id = window.requestIdleCallback(() => setIdle(true));
      return () => window.cancelIdleCallback(id);
    }
    const id = globalThis.setTimeout(() => setIdle(true), 100);
    return () => globalThis.clearTimeout(id);
  }, []);
  const navigate = useAppNavigate();
  const activePanel = useChatShellStore((state) => state.activePanel);
  const setActivePanel = useChatShellStore((state) => state.setActivePanel);
  const clearSettingsNavigationIntent = useChatShellStore((state) => state.clearSettingsNavigationIntent);

  const handleSettingsOpenChange = useCallback((open: boolean) => {
    if (open) {
      setActivePanel('settings');
      return;
    }
    setActivePanel('none');
    clearSettingsNavigationIntent();
  }, [clearSettingsNavigationIntent, setActivePanel]);

  const handleNavigateToPath = useCallback((path: string) => {
    clearSettingsNavigationIntent();
    if (path.startsWith('/memory')) {
      setActivePanel('memory');
    } else if (path.startsWith('/tasks')) {
      setActivePanel('tasks');
    } else if (path === '/timeline' || path.startsWith('/timeline/')) {
      setActivePanel('timeline');
    } else {
      setActivePanel('none');
    }
    navigate(path);
  }, [clearSettingsNavigationIntent, navigate, setActivePanel]);

  useEffect(() => {
    let dispose: (() => void | Promise<void>) | undefined;
    let cancelled = false;

    const registerHandler = async () => {
      const nextDispose = await registerDesktopOpenSettingsHandler(() => {
        clearSettingsNavigationIntent();
        setActivePanel('settings');
      });
      if (cancelled) {
        await nextDispose();
        return;
      }
      dispose = nextDispose;
    };

    void registerHandler();

    return () => {
      cancelled = true;
      void dispose?.();
    };
  }, [clearSettingsNavigationIntent, setActivePanel]);

  if (!idle && activePanel !== 'settings') return null;
  return (
    <Suspense fallback={null}><SettingsCenterDialog
      open={activePanel === 'settings'}
      onOpenChange={handleSettingsOpenChange}
      onNavigateToPath={handleNavigateToPath}
    /></Suspense>
  );
};

export default ShellOverlays;

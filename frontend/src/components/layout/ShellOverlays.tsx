import { lazy, Suspense, useCallback, useEffect } from 'react';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useChatShellStore } from '@/stores';
import { registerDesktopOpenSettingsHandler } from '@/runtime/desktop';
const SettingsCenterDialog = lazy(() => import('./SettingsCenterDialog'));

const ShellOverlays = () => {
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
    } else if (path === '/timeline') {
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

  if (activePanel !== 'settings') return null;
  return (
    <Suspense fallback={null}><SettingsCenterDialog
      open
      onOpenChange={handleSettingsOpenChange}
      onNavigateToPath={handleNavigateToPath}
    /></Suspense>
  );
};

export default ShellOverlays;

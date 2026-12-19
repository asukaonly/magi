/**
 * Root App component.
 */
import React, { useEffect, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import AppRouter from './router';
import { AppToaster } from './components/ui/sonner';
import { PluginRequestRecoveryDialog } from './components/plugins/PluginRequestRecoveryDialog';
import { useThemeStore } from './stores/theme';

function ThemedToaster() {
  const theme = useThemeStore(state => state.resolvedTheme);
  return <AppToaster theme={theme} />;
}

const App: React.FC = () => {
  const [queryClient] = useState(() => new QueryClient());
  useEffect(() => () => queryClient.clear(), [queryClient]);
  return (
    <QueryClientProvider client={queryClient}>
      <AppRouter />
      <ThemedToaster />
      <PluginRequestRecoveryDialog />
    </QueryClientProvider>
  );
};

export default App;

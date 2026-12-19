import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router';
import fixtures from '../../../../contracts/api/frontend-config-examples.json';
import '@/index.css';
import '@/i18n';
import { apiClient } from '@/api/client';
import SettingsCenterDialog from '@/components/layout/SettingsCenterDialog';
import { setCenterStorageScope } from '@/runtime/center-storage';
import { useThemeStore } from '@/stores/theme';

// Exercise the production settings layout and response parsers without a desktop service.
const config = structuredClone(fixtures.config);
config.data.preferences.developer_mode = true;
const responses: Record<string, unknown> = {
  '/config/': config,
  '/control/settings': { permission_mode: 'high_only', plan_approval_required: true, revision: 'a'.repeat(64) },
  '/code_agent/settings': fixtures.codeAgentSettings,
  '/code_agent/probe': fixtures.codeAgentProbe,
  '/plugins': { plugins: [] },
  '/plugins/registry': { registry_version: '5', install_fingerprint: 'test', plugins: [] },
};
apiClient.defaults.adapter = async (request) => {
  const path = request.url?.split('?')[0] ?? '';
  if (request.method !== 'get' || !(path in responses)) {
    throw new Error(`Unexpected settings request: ${path}`);
  }
  return { config: request, data: structuredClone(responses[path]), headers: {}, status: 200, statusText: 'OK' };
};

setCenterStorageScope('settings-test', '1');
useThemeStore.getState().setMode('system', { persist: false });
createRoot(document.getElementById('root')!).render(
  <MemoryRouter>
    <SettingsCenterDialog open onOpenChange={() => undefined} />
  </MemoryRouter>,
);

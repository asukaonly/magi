import { createRoot } from 'react-dom/client';
import { z } from 'zod';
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
const permissionKey = 'fixture-media-permission';
const mediaTest = new URLSearchParams(location.search).get('vision');
const mediaUpdate = z.object({ preferences: z.object({ allow_media_grounding_for_conversation: z.boolean() }) });
if (mediaTest !== null) {
  config.data.llm.selections.core.capabilities.vision = mediaTest === 'true';
  config.data.preferences.allow_media_grounding_for_conversation = sessionStorage.getItem(permissionKey) !== 'false';
}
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
  if (mediaTest !== null && request.method === 'put' && path === '/config/') {
    const payload: unknown = typeof request.data === 'string' ? JSON.parse(request.data) : request.data;
    const allowed = mediaUpdate.parse(payload).preferences.allow_media_grounding_for_conversation;
    sessionStorage.setItem(permissionKey, String(allowed));
    config.data.preferences.allow_media_grounding_for_conversation = allowed;
    document.documentElement.dataset.savedPermission = String(allowed);
  } else if (request.method !== 'get' || !(path in responses)) {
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

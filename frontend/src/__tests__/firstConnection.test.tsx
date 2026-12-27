import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import examples from '../../../contracts/api/frontend-config-examples.json';

const { invoke, status, template, translate } = vi.hoisted(() => ({
  invoke: vi.fn(), status: vi.fn(), template: vi.fn(), translate: (key: string) => key,
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate, i18n: { language: 'en' } }) }));
vi.mock('@/i18n', () => ({ default: { t: translate, language: 'en' } }));
vi.mock('@/runtime/service-recovery', () => ({ observeLocalServiceRecovery: () => () => undefined }));
vi.mock('@/runtime/updater', () => ({ scheduleStartupUpdateCheck: vi.fn() }));
vi.mock('@/runtime/desktop-notifications', () => ({ syncDesktopNotificationPreferences: vi.fn() }));
vi.mock('@/hooks/clearAllMemory', () => ({ recoverPendingCenterMaintenance: vi.fn() }));
vi.mock('@/api/client', () => ({ configureApiClient: vi.fn() }));
vi.mock('@/api/modules/config', () => ({
  configApi: { get: async () => examples.config, getOnboardingStatus: status, getOnboardingTemplate: template },
}));
vi.mock('@/components/plugins/PluginRequestRecoveryDialog', () => ({ PluginRequestRecoveryDialog: () => null }));
vi.mock('@/components/plugins/PluginInstallPanel', () => ({ PluginInstallPanel: () => null }));
vi.mock('@/components/ui/sonner', () => ({ AppToaster: () => null }));
vi.mock('@/components/layout/MainLayout', () => ({ default: () => <main>Connected app</main> }));
vi.mock('@/components/onboarding/OnboardingFlow', async () => {
  const { useSampleSetup } = await import('@/components/onboarding/SampleSetup');
  function SetupPage() {
    return <main>{useSampleSetup()?.seen ? 'Setup after sample' : 'Model setup'}</main>;
  }
  return { default: SetupPage };
});
vi.mock('@/components/demo/DemoVisit', () => ({
  default: ({ onOpened, onExit }: import('@/components/demo/visit').DemoVisitProps) =>
    <button onClick={() => { onOpened?.(); onExit('location'); }}>Start setup</button>,
}));

const serverId = 'cde1b1d1-7f23-4b95-a5d4-04e84d209af0';
const local = { id: 'local', mode: 'local' };
const remote = {
  mode: 'remote', id: 'd342e331-8f68-4268-935b-d45840c06581', name: 'Home',
  api_base_url: 'https://center.example/api', server_id: serverId, client_id: 'a0c4c092-b043-4767-a2a7-041ad6194b8c',
};

function pause() {
  let resume!: () => void;
  const pending = new Promise<void>((resolve) => { resume = resolve; });
  return { pending, resume };
}

const worker = vi.fn();
async function chooseLocation() {
  const { RuntimeBootstrap } = await import('@/components/connections/RuntimeBootstrap');
  render(<RuntimeBootstrap />);
  fireEvent.click(await screen.findByRole('button', { name: 'welcome.getStarted' }));
  const next = screen.getByRole('button', { name: 'actions.next' });
  await waitFor(() => expect(next).toBeEnabled());
  return next;
}

describe('first connection handoff', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.resetAllMocks();
    vi.stubGlobal('__TAURI_INTERNALS__', {});
    window.history.replaceState({}, '', '/');
    localStorage.clear();
    let active: string | null = null;
    status.mockResolvedValue(examples.onboardingStatus);
    template.mockResolvedValue(examples.onboardingTemplate);
    invoke.mockImplementation(async (command: string, args?: { profileId: string }) => {
      const mode = active === 'local' ? 'local' : 'remote';
      const identity = { serverId, mode, profileId: active, dataEpoch: 'd', contentEpoch: 'c' };
      switch (command) {
        case 'list_connection_profiles':
          return { state: { version: 1, active_profile_id: active, profiles: [local, remote] }, supports_remote: true };
        case 'select_connection_profile':
          active = args?.profileId ?? null;
          return;
        case 'connect_active_profile':
          return { ...identity, ok: true, connectionGeneration: 1, sessionToken: 'x'.repeat(64),
            baseUrl: mode === 'local' ? 'http://127.0.0.1:19080/api' : remote.api_base_url, expiresAtMs: null, localServicePid: null };
        case 'poll_connection_startup':
          await worker();
          return { ready: true, phase: 'ready', connectionGeneration: 1 };
        case 'confirm_offline_connection':
          return { ...identity, version: 1, verifiedAtMs: Date.now() };
        default: return null;
      }
    });
  });

  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('carries a viewed sample across the first redirect without writing its state to a profile', async () => {
    const { RuntimeBootstrap } = await import('@/components/connections/RuntimeBootstrap');
    render(<RuntimeBootstrap />);
    fireEvent.click(await screen.findByRole('button', { name: 'welcome.trySample' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Start setup' }));
    const next = screen.getByRole('button', { name: 'actions.next' });
    await waitFor(() => expect(next).toBeEnabled());
    fireEvent.click(next);
    expect(await screen.findByText('Setup after sample')).toBeVisible();
    expect(invoke.mock.calls.find(([name]) => name === 'select_connection_profile')?.[1]).toEqual({ profileId: 'local' });
    expect(JSON.stringify(localStorage)).not.toMatch(/sample|demo/i);
  });

  it('keeps the same location controls through worker startup, redirects and template loading', async () => {
    const service = pause();
    const eligibility = pause();
    const config = pause();
    worker.mockReturnValue(service.pending);
    status.mockImplementation(async () => { await eligibility.pending; return examples.onboardingStatus; });
    template.mockImplementation(async () => { await config.pending; return examples.onboardingTemplate; });

    const next = await chooseLocation();
    const location = screen.getByRole('radio', { name: 'location.local.title' });
    const expectPending = (label: string) => {
      expect(location).toBeVisible();
      expect(location).toBeChecked();
      expect(location).toBeDisabled();
      expect(next).toBeVisible();
      expect(next).toBeDisabled();
      expect(next).toHaveAccessibleName(label);
      expect(screen.getByRole('button', { name: 'actions.previous' })).toBeDisabled();
    };
    fireEvent.click(next);
    await waitFor(() => expect(worker).toHaveBeenCalledOnce());
    expectPending('location.starting');
    fireEvent.click(next);
    await act(async () => service.resume());
    await waitFor(() => expect(status).toHaveBeenCalled());
    expectPending('location.preparing');
    await act(async () => eligibility.resume());
    await waitFor(() => expect(template).toHaveBeenCalled());
    expectPending('location.preparing');
    await act(async () => config.resume());
    expect(await screen.findByText('Model setup')).toBeVisible();
    expect(location).not.toBeInTheDocument();
    expect(invoke.mock.calls.filter(([name]) => name === 'select_connection_profile')).toHaveLength(1);
  });

  it('opens a completed remote center without opening model setup', async () => {
    status.mockResolvedValue({ data: { completed: true } });
    const next = await chooseLocation();
    fireEvent.click(screen.getByRole('radio', { name: 'location.remote.title' }));
    fireEvent.click(next);
    fireEvent.click(screen.getByRole('button', { name: 'connections.connect' }));
    expect(await screen.findByText('Connected app')).toBeVisible();
    expect(screen.queryByLabelText('connections.address')).not.toBeInTheDocument();
    expect(template).not.toHaveBeenCalled();
  });

  it.each([
    [worker, 'bootstrap.retry'],
    [status, 'shell.retryOnboardingStatus'],
    [template, 'page.retryLoadConfig'],
  ] as const)('exposes retry after a failed request (%s, %s)', async (request, retryLabel) => {
    request.mockRejectedValueOnce(new Error('Unavailable'));
    fireEvent.click(await chooseLocation());
    const retry = await screen.findByRole('button', { name: retryLabel });
    await waitFor(() => expect(retry).toBeEnabled());
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    fireEvent.click(retry);
    expect(await screen.findByText('Model setup')).toBeVisible();
  });
});

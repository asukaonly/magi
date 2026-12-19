import { useState } from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import {
  ApiContractError,
  parsePrivacyFilterTestResponse,
  parseSecurityStatusResponse,
} from '@/api/config-contract';
import {
  configApi,
  DEFAULT_SYSTEM_CONFIG,
  type PrivacyFilterConfig,
  type SystemConfig,
} from '@/api/modules/config';
import { SettingsPrivacySection } from '@/components/settings/SettingsPrivacySection';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params && typeof params.rule === 'string'
        ? `${key}:${params.rule}`
        : params && typeof params.host === 'string'
          ? `${key}:${params.host}`
          : key,
  }),
}));

vi.mock('@/api/modules/config', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/config')>('@/api/modules/config');
  return {
    ...actual,
    configApi: {
      ...actual.configApi,
      getSecurityStatus: vi.fn(),
      testPrivacyFilter: vi.fn(),
    },
  };
});

function PrivacySectionHarness({
  initialConfig = structuredClone(DEFAULT_SYSTEM_CONFIG),
  savedPrivacyFilter,
  onNavigateToMemoryData,
  onNavigateToMemorySources,
}: {
  initialConfig?: SystemConfig;
  savedPrivacyFilter?: PrivacyFilterConfig;
  onNavigateToMemoryData?: () => void;
  onNavigateToMemorySources?: () => void;
}) {
  const [draftConfig, setDraftConfig] = useState<SystemConfig>(initialConfig);
  const patchDraftConfig = (updater: (draft: SystemConfig) => void) => {
    setDraftConfig((previous) => {
      const next = structuredClone(previous);
      updater(next);
      return next;
    });
  };
  return (
    <SettingsPrivacySection
      draftConfig={draftConfig}
      savedPrivacyFilter={savedPrivacyFilter ?? initialConfig.memory.privacy_filter}
      patchDraftConfig={patchDraftConfig}
      onNavigateToMemoryData={onNavigateToMemoryData}
      onNavigateToMemorySources={onNavigateToMemorySources}
    />
  );
}

describe('SettingsPrivacySection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(configApi.getSecurityStatus).mockResolvedValue({
      secret_storage: {
        backend: 'macos_keychain',
        secure: true,
        detail: 'macOS Keychain Services active',
      },
      privacy_filter_enabled: true,
      default_action: 'local_only',
      redact_cloud_egress: true,
      blocked_domain_count: 2,
      blocked_path_count: 2,
      default_blocked_domain_patterns: ['*.bank', '*/login*'],
      default_blocked_path_patterns: ['*.env', '*/.ssh/*'],
    });
    vi.mocked(configApi.testPrivacyFilter).mockResolvedValue({
      action: 'local_only',
      matched_rule: '*.bank',
      reason: 'blocked_domain_pattern',
      evaluated_rules: 'draft',
      chat_llm_is_local: false,
      recipients: {
        core: 'remote_or_unknown', auxiliary: 'local_endpoint', memory_summarizer: 'remote_or_unknown',
        embedding: 'off', vector_storage: 'service',
      },
      cloud_egress_outcome: 'blocked_local_only',
      redacted_text: '',
      was_redacted: false,
    });
  });

  it('displays credential storage status and splits ingestion and cloud egress dry-run answers', async () => {
    const user = userEvent.setup();
    const initial = structuredClone(DEFAULT_SYSTEM_CONFIG);
    initial.memory.privacy_filter = {
      enabled: true,
      default_action: 'local_only',
      blocked_domain_patterns: ['custom.bank'],
      blocked_path_patterns: ['*.secret'],
      redact_cloud_egress: true,
    };

    render(<PrivacySectionHarness initialConfig={initial} />);

    expect(
      await screen.findByText('settings.privacy.securityStatus.backends.macos_keychain'),
    ).toBeInTheDocument();
    expect(screen.getByText('settings.privacy.securityStatus.badgeSecure')).toBeInTheDocument();
    expect(screen.getByText('settings.privacy.tester.scopeSaved')).toBeInTheDocument();
    expect(screen.getByText('custom.bank')).toBeInTheDocument();

    const domainInput = screen.getByLabelText('settings.privacy.filter.domainsTitle');
    await user.type(domainInput, '*.corp.internal{Enter}');
    expect(screen.getByText('*.corp.internal')).toBeInTheDocument();
    expect(screen.getByText('settings.privacy.tester.scopeDraft')).toBeInTheDocument();

    await user.click(
      screen.getByRole('button', { name: 'settings.privacy.filter.removePattern custom.bank' }),
    );
    expect(screen.queryByText('custom.bank')).not.toBeInTheDocument();

    const restoreButtons = screen.getAllByRole('button', {
      name: 'settings.privacy.filter.restoreDefaults',
    });
    await user.click(restoreButtons[0]);
    expect(screen.getByText('*.bank')).toBeInTheDocument();
    expect(screen.getByText('*/login*')).toBeInTheDocument();

    await user.type(
      screen.getByLabelText('settings.privacy.tester.urlLabel'),
      'https://portal.my.bank/account',
    );
    await user.type(
      screen.getByLabelText('settings.privacy.tester.textLabel'),
      'token sk-live-1234567890abcdef',
    );
    await user.click(screen.getByRole('button', { name: 'settings.privacy.tester.run' }));

    await waitFor(() =>
      expect(configApi.testPrivacyFilter).toHaveBeenCalledWith(
        expect.objectContaining({
          url: 'https://portal.my.bank/account',
          sample_text: 'token sk-live-1234567890abcdef',
          privacy_filter: expect.objectContaining({
            blocked_domain_patterns: ['*.bank', '*/login*'],
          }),
        }),
      ),
    );

    const resultBox = await screen.findByTestId('privacy-rule-tester-result');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.evaluatedDraft');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.ingestionQuestion');
    expect(screen.getByText('settings.privacy.tester.actions.local_only')).toHaveClass('status-warning');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.matchedRule:*.bank');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.cloudEgressQuestion');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.egressOutcomes.blocked_local_only');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.recipientNames.auxiliary');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.recipientStatus.local_endpoint');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.recipientStatus.remote_or_unknown');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.recipientStatus.off');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.recipientStatus.service');
    expect(resultBox).not.toHaveTextContent('settings.privacy.tester.redactedPreview');
  });

  it('omits draft override when rules match saved config and validates generated response contracts', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.testPrivacyFilter).mockResolvedValue({
      action: 'allow',
      matched_rule: null,
      reason: null,
      evaluated_rules: 'saved',
      chat_llm_is_local: false,
      recipients: {
        core: 'remote_or_unknown', auxiliary: 'local_endpoint', memory_summarizer: 'remote_or_unknown',
        embedding: 'off', vector_storage: 'service',
      },
      cloud_egress_outcome: 'sent_redacted',
      redacted_text: 'https://example.com/?api_key=[REDACTED]',
      was_redacted: true,
    });

    render(<PrivacySectionHarness />);
    await screen.findByTestId('privacy-secret-storage-card');

    await user.type(
      screen.getByLabelText('settings.privacy.tester.urlLabel'),
      'https://example.com/?api_key=sk-live-1234567890abcdef',
    );
    await user.click(screen.getByRole('button', { name: 'settings.privacy.tester.run' }));

    await waitFor(() =>
      expect(configApi.testPrivacyFilter).toHaveBeenCalledWith({
        url: 'https://example.com/?api_key=sk-live-1234567890abcdef',
        path: '',
        sample_text: '',
      }),
    );

    const resultBox = await screen.findByTestId('privacy-rule-tester-result');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.evaluatedSaved');
    expect(resultBox).toHaveTextContent('settings.privacy.tester.egressOutcomes.sent_redacted');
    expect(resultBox).toHaveTextContent('https://example.com/?api_key=[REDACTED]');

    expect(() => parseSecurityStatusResponse({ success: true, message: 'OK', data: {} })).toThrow(ApiContractError);
    expect(() => parsePrivacyFilterTestResponse({ success: true, message: 'OK', data: { action: 'invalid' } })).toThrow(ApiContractError);
  });

  it('invalidates prior predictions on edits, failed retries and late responses', async () => {
    const user = userEvent.setup();
    render(<PrivacySectionHarness />);
    const sample = screen.getByLabelText('settings.privacy.tester.textLabel');
    const run = () => user.click(screen.getByRole('button', { name: 'settings.privacy.tester.run' }));
    const result = () => screen.queryByTestId('privacy-rule-tester-result');
    await user.type(sample, 'first');
    await run();
    expect(result()).toBeInTheDocument();
    await user.type(screen.getByLabelText('settings.privacy.filter.domainsTitle'), 'example.test{Enter}');
    expect(result()).toBeNull();
    await run();
    vi.mocked(configApi.testPrivacyFilter).mockRejectedValueOnce(new Error('offline'));
    await run();
    expect(await screen.findByText('offline')).toBeInTheDocument();
    expect(result()).toBeNull();

    let rejectLate!: (error: Error) => void;
    vi.mocked(configApi.testPrivacyFilter).mockReturnValueOnce(new Promise((_, reject) => { rejectLate = reject; }));
    await run();
    await user.type(sample, ' changed');
    await run();
    await act(async () => { rejectLate(new Error('stale failure')); });
    expect(screen.queryByText('stale failure')).toBeNull();
    expect(result()).toBeInTheDocument();
  });

  it('wires ambient lookup, diagnostic log toggles, and data-control navigation shortcuts', async () => {
    const user = userEvent.setup();
    const onMemoryData = vi.fn();
    const onMemorySources = vi.fn();

    render(
      <PrivacySectionHarness
        onNavigateToMemoryData={onMemoryData}
        onNavigateToMemorySources={onMemorySources}
      />,
    );

    await screen.findByTestId('privacy-secret-storage-card');

    const ipToggle = screen.getByRole('switch', { name: 'settings.ambientLookups.ipLocationLabel' });
    const weatherToggle = screen.getByRole('switch', {
      name: 'settings.ambientLookups.manualEntryWeatherLabel',
    });
    const diagToggle = screen.getByRole('switch', {
      name: 'settings.diagnostics.fullContentLoggingLabel',
    });

    expect(ipToggle).toHaveAttribute('aria-checked', 'false');
    expect(weatherToggle).toHaveAttribute('aria-checked', 'false');
    expect(diagToggle).toHaveAttribute('aria-checked', 'false');

    await user.click(ipToggle);
    await user.click(weatherToggle);
    await user.click(diagToggle);

    expect(ipToggle).toHaveAttribute('aria-checked', 'true');
    expect(weatherToggle).toHaveAttribute('aria-checked', 'true');
    expect(diagToggle).toHaveAttribute('aria-checked', 'true');

    await user.click(
      screen.getByRole('button', { name: 'settings.privacy.dataControl.forgetBySource' }),
    );
    await user.click(
      screen.getByRole('button', { name: 'settings.privacy.dataControl.backupAndClear' }),
    );
    expect(onMemorySources).toHaveBeenCalledTimes(1);
    expect(onMemoryData).toHaveBeenCalledTimes(1);
  });
});

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import { DEFAULT_SYSTEM_CONFIG, type SystemConfig } from '@/api/modules/config';
import { SettingsPersonalityRuntimeSection } from '@/components/settings/SettingsPersonalityRuntimeSection';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

function RuntimeSettingsHarness({ initial }: { initial?: Partial<SystemConfig['personalitySettings']> }) {
  const [draft, setDraft] = useState<SystemConfig>(() => ({
    ...structuredClone(DEFAULT_SYSTEM_CONFIG),
    personalitySettings: {
      ...DEFAULT_SYSTEM_CONFIG.personalitySettings,
      ...initial,
    },
  }));

  return (
    <MemoryRouter>
      <SettingsPersonalityRuntimeSection
        draftConfig={draft}
        patchDraftConfig={(updater) => {
          setDraft((prev) => {
            const next = structuredClone(prev);
            updater(next);
            return next;
          });
        }}
      />
    </MemoryRouter>
  );
}

describe('SettingsPersonalityRuntimeSection', () => {
  it('omits deep persona toggle and keeps relationship memory and session carryover independent', async () => {
    const user = userEvent.setup();
    render(
      <RuntimeSettingsHarness
        initial={{
          state_memory_enabled: true,
          state_transition_enabled: true,
        }}
      />,
    );

    const memorySwitch = screen.getByRole('switch', { name: 'settings.personalitySettings.stateMemoryLabel' });
    const carryoverSwitch = screen.getByRole('switch', { name: 'settings.personalitySettings.stateTransitionLabel' });

    expect(screen.queryByRole('switch', { name: 'settings.personalitySettings.deepPersonaLabel' })).not.toBeInTheDocument();
    expect(memorySwitch).toBeChecked();
    expect(carryoverSwitch).toBeChecked();

    // Disabling long-term relationship memory must not turn off session carryover.
    await user.click(memorySwitch);
    expect(memorySwitch).not.toBeChecked();
    expect(carryoverSwitch).toBeChecked();

    // Toggling session carryover off and back on must not force relationship memory back on.
    await user.click(carryoverSwitch);
    expect(carryoverSwitch).not.toBeChecked();
    expect(memorySwitch).not.toBeChecked();

    await user.click(carryoverSwitch);
    expect(carryoverSwitch).toBeChecked();
    expect(memorySwitch).not.toBeChecked();
  });
});

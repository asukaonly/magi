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

  it('keeps background reflection and proactive sharing aligned with relationship memory dependency', async () => {
    const user = userEvent.setup();
    render(
      <RuntimeSettingsHarness
        initial={{
          state_memory_enabled: true,
          state_transition_enabled: true,
          background_reflection_enabled: true,
          proactive_sharing_enabled: true,
        }}
      />,
    );

    const memorySwitch = screen.getByRole('switch', { name: 'settings.personalitySettings.stateMemoryLabel' });
    const carryoverSwitch = screen.getByRole('switch', { name: 'settings.personalitySettings.stateTransitionLabel' });
    const reflectionSwitch = screen.getByRole('switch', { name: 'personality.thoughts.enable' });
    const sharingSwitch = screen.getByRole('switch', { name: 'personality.thoughts.share' });

    expect(reflectionSwitch).toBeChecked();
    expect(sharingSwitch).toBeChecked();

    // Disabling state_memory_enabled must also turn off dependent reflection and sharing switches,
    // while leaving session carryover untouched.
    await user.click(memorySwitch);
    expect(memorySwitch).not.toBeChecked();
    expect(reflectionSwitch).not.toBeChecked();
    expect(sharingSwitch).not.toBeChecked();
    expect(carryoverSwitch).toBeChecked();

    // Enabling proactive sharing re-enables its state_memory_enabled prerequisite.
    await user.click(sharingSwitch);
    expect(sharingSwitch).toBeChecked();
    expect(memorySwitch).toBeChecked();
  });

  it('displays reflection and sharing as off when loaded config has relationship memory disabled', () => {
    render(
      <RuntimeSettingsHarness
        initial={{
          state_memory_enabled: false,
          state_transition_enabled: true,
          background_reflection_enabled: true,
          proactive_sharing_enabled: true,
        }}
      />,
    );

    expect(screen.getByRole('switch', { name: 'personality.thoughts.enable' })).not.toBeChecked();
    expect(screen.getByRole('switch', { name: 'personality.thoughts.share' })).not.toBeChecked();
  });
});

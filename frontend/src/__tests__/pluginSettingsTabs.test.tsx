import { useState } from 'react';
import { render, screen, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import PluginSettingsTabs from '@/components/settings/PluginSettingsTabs';
import type { PluginSettingsLayoutSpec } from '@/api/modules/plugins';

const layout: PluginSettingsLayoutSpec = {
  kind: 'tabs', controller_key: 'mode', tabs: [
    { tab_id: 'A', value: 'a', label: 'First' },
    { tab_id: 'B', value: 'b', label: 'Missing', available: false },
    { tab_id: 'C', value: 'c', label: 'Last' },
  ],
};

afterEach(async () => { await act(async () => { await i18n.changeLanguage('en'); }); });

it('moves focus without committing a source change until activation', async () => {
  await i18n.changeLanguage('zh-CN');
  const user = userEvent.setup();
  const changed = vi.fn();
  function Settings() {
    const [mode, setMode] = useState('a');
    return <PluginSettingsTabs layout={layout} values={{mode}} onChange={(key, value) => {
      changed(key, value);
      if (typeof value !== 'string') throw new Error('Expected a string mode');
      setMode(value);
    }}>{mode}</PluginSettingsTabs>;
  }
  render(<Settings />);
  expect(screen.getByRole('tablist')).toHaveAccessibleName('数据来源');
  await user.tab();
  expect(screen.getByRole('tab', {name: 'First'})).toHaveFocus();
  await user.keyboard('{ArrowRight}');
  const last = screen.getByRole('tab', {name: 'Last'});
  expect(last).toHaveFocus();
  expect(changed).not.toHaveBeenCalled();
  expect(screen.getByRole('tabpanel', {name: 'First'})).toHaveTextContent('a');
  await user.keyboard('{Enter}');
  expect(changed).toHaveBeenCalledWith('mode', 'c');
  expect(screen.getByRole('tabpanel', {name: 'Last'})).toHaveTextContent('c');
  expect(last).toHaveFocus();
});

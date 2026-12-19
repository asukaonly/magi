import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { TTSProviderFields } from '@/components/config-forms/TTSProviderFields';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it('binds speech connection labels and keeps protocol edits local to the draft', async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  const value = { enabled: true, protocol: 'openai_compatible', base_url: '', timeout: 90 } as const;
  render(<TTSProviderFields value={value} onChange={onChange} />);

  const selector = screen.getByRole('button', { name: 'tts.protocol' });
  const endpoint = screen.getByRole('textbox', { name: 'tts.endpoint' });
  expect(screen.getByText('tts.protocol')).toHaveAttribute('for', selector.id);
  expect(screen.getByText('tts.endpoint')).toHaveAttribute('for', endpoint.id);
  expect(endpoint).toHaveAttribute('placeholder', 'http://127.0.0.1:8880/v1');
  expect(endpoint).toHaveClass('placeholder:text-muted-foreground');
  expect(screen.getByRole('spinbutton', { name: 'tts.timeout' })).toHaveValue(90);
  await user.click(screen.getByText('tts.protocol'));
  await user.click(screen.getByRole('button', { name: 'tts.protocols.dashscope' }));
  expect(onChange).toHaveBeenCalledWith({ ...value, protocol: 'dashscope' });
});

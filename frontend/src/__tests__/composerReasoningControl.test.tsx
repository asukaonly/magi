import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ComposerReasoningControl } from '@/components/chat/ComposerReasoningControl';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: { mode?: string }) => {
      const labels: Record<string, string> = {
        'chat.reasoning.auto.label': 'Auto',
        'chat.reasoning.fast.label': 'Fast',
        'chat.reasoning.deep.label': 'Deep',
        'chat.reasoning.fixed': 'Set depth',
        'chat.reasoning.effort.xhigh': 'XHigh',
        'chat.reasoning.effort.low': 'Low',
        'chat.reasoning.effort.high': 'High',
        'chat.reasoning.controlLabel': 'Choose how to handle this message',
      };
      if (key === 'chat.reasoning.controlTitle') {
        return `This message: ${options?.mode}`;
      }
      return labels[key] ?? key;
    },
  }),
}));

describe('ComposerReasoningControl', () => {
  it('keeps the toolbar affordance visually stable for an inline modifier', () => {
    render(
      <ComposerReasoningControl
        value="fast"
        onChange={() => undefined}
      />,
    );

    expect(
      screen.getByRole('button', { name: 'Choose how to handle this message' }),
    ).toHaveAttribute('title', 'This message: Fast');
    expect(screen.queryByText('Fast')).not.toBeInTheDocument();
  });

  it('lets the user choose a modifier from the unchanged icon control', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(
      <ComposerReasoningControl
        value="auto"
        onChange={onChange}
      />,
    );

    await user.click(
      screen.getByRole('button', { name: 'Choose how to handle this message' }),
    );
    expect(screen.queryByText('Set depth')).not.toBeInTheDocument();
    expect(screen.queryByText('chat.reasoning.auto.description')).not.toBeInTheDocument();
    expect(screen.queryByText('chat.reasoning.fast.description')).not.toBeInTheDocument();
    expect(screen.queryByText('chat.reasoning.deep.description')).not.toBeInTheDocument();
    await user.click(screen.getByText('Fast'));
    expect(onChange).toHaveBeenCalledWith('fast');
  });

  it('limits the keyboard submenu to the model and shows the current level', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<ComposerReasoningControl value="auto" onChange={onChange}
      efforts={['low', 'xhigh']} fixedEffort="xhigh" />);
    const button = screen.getByRole('button');
    expect(button).toHaveTextContent('XHigh');
    expect(button).toHaveAttribute('title', 'This message: XHigh');
    await user.click(button);
    await user.keyboard('{End}{ArrowRight}');
    expect(await screen.findByRole('menuitemradio', { name: 'XHigh' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getAllByRole('menuitemradio')).toHaveLength(2);
    expect(screen.queryByText('High')).not.toBeInTheDocument();
    await user.click(screen.getByRole('menuitemradio', { name: 'Low' }));
    expect(onChange).toHaveBeenCalledExactlyOnceWith('low');
  });

  it('keeps all controls within one menu on narrow screens', async () => {
    const media = window.matchMedia('all');
    const mock = vi.spyOn(window, 'matchMedia').mockReturnValue({ ...media, matches: true });
    try {
      const onChange = vi.fn();
      const user = userEvent.setup();
      render(<ComposerReasoningControl value="auto" onChange={onChange} efforts={['low', 'high']} />);
      await user.click(screen.getByRole('button'));
      expect(screen.getAllByRole('menu')).toHaveLength(1);
      expect(screen.getAllByRole('menuitem')).toHaveLength(3);
      await user.click(screen.getByRole('menuitemradio', { name: 'High' }));
      expect(onChange).toHaveBeenCalledExactlyOnceWith('high');
    } finally {
      mock.mockRestore();
    }
  });
});

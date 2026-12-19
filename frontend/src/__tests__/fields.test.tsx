import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { SelectField } from '@/components/config-forms/fields';

describe('SelectField', () => {
  it('restores the labeled trigger on document Escape and continues in tab order', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<>
      <label htmlFor="voice">Voice model</label>
      <SelectField id="voice" searchable searchThreshold={0} searchPlaceholder="Search models" allowEmpty={false}
        options={[{value: 'a', label: 'Model A'}]} onChange={onChange} />
      <input aria-label="Next setting" />
    </>);
    const trigger = screen.getByLabelText('Voice model');
    await user.click(trigger);
    expect(screen.getByRole('textbox', {name: 'Search models'})).toHaveFocus();
    fireEvent.keyDown(document, {key: 'Escape'});
    await waitFor(() => expect(trigger).toHaveFocus());
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.tab();
    expect(screen.getByRole('textbox', {name: 'Next setting'})).toHaveFocus();
    expect(onChange).not.toHaveBeenCalled();
  });

  it('lets an outside click transfer focus to the next setting', async () => {
    const user = userEvent.setup();
    render(<>
      <SelectField searchable searchThreshold={0} allowEmpty={false}
        options={[{value: 'a', label: 'Model A'}]} />
      <input aria-label="Next setting" />
    </>);
    await user.click(screen.getByRole('button'));
    const next = screen.getByRole('textbox', {name: 'Next setting'});
    await user.click(next);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(next).toHaveFocus();
  });

  it('does not render an empty placeholder option when empty selection is disallowed', async () => {
    const user = userEvent.setup();

    render(
      <SelectField
        value="manual"
        onChange={vi.fn()}
        allowEmpty={false}
        placeholder="请选择"
        options={[
          { label: 'Manual', value: 'manual' },
          { label: 'Interval', value: 'interval' },
        ]}
      />
    );

    await user.click(screen.getByRole('button'));

    expect(screen.queryByRole('button', { name: '请选择' })).not.toBeInTheDocument();
  });

  it('does not allow selecting disabled options', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();

    render(
      <SelectField
        value="ready"
        onChange={onChange}
        allowEmpty={false}
        options={[
          { label: 'Ready', value: 'ready' },
          { label: 'Unavailable', value: 'unavailable', disabled: true },
        ]}
      />
    );

    await user.click(screen.getByRole('button'));

    const disabledOption = screen.getByRole('button', { name: 'Unavailable' });
    expect(disabledOption).toBeDisabled();

    await user.click(disabledOption);
    expect(onChange).not.toHaveBeenCalled();
  });
});

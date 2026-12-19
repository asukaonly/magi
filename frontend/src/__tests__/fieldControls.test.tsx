import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { FieldRow } from '@/components/ui/field-row';
import { elevatedField } from '@/components/ui/field-styles';
import { Input } from '@/components/ui/input';
import { SecretField } from '@/components/ui/secret-field';
import { Textarea } from '@/components/ui/textarea';

describe('Field controls', () => {
  it('retains the full placeholder color for examples on elevated surfaces', () => {
    render(<Input className={elevatedField} placeholder="http://127.0.0.1:8880/v1" />);
    expect(screen.getByRole('textbox')).toHaveClass('placeholder:text-muted-foreground');
  });

  it('connects errors and hints to the input without changing its identity', async () => {
    const user = userEvent.setup();
    const field = (error?: string) => (
      <FieldRow label="Model" hint="Enter a model" error={error}>
        {(attrs) => <Input {...attrs} density="compact" />}
      </FieldRow>
    );
    const { rerender } = render(field());
    const input = screen.getByLabelText('Model');
    await user.click(screen.getByText('Model'));
    expect(input).toHaveFocus();
    expect(input).toHaveAccessibleDescription('Enter a model');
    expect(input).not.toHaveAttribute('density');
    expect(input).toHaveClass('h-8');
    rerender(field('Required'));
    expect(screen.getByRole('alert')).toHaveTextContent('Required');
    expect(input).toHaveAccessibleDescription('Enter a model Required');
    expect(input).toBeInvalid();
    rerender(field());
    expect(input).toBeValid();
    expect(input).toHaveAccessibleDescription('Enter a model');
  });

  it('isolates visibility by field, supports keyboard use, and preserves native ids and states', async () => {
    const user = userEvent.setup();
    const labels = { showLabel: 'Show', hideLabel: 'Hide' };
    render(
      <>
        <FieldRow id="api" label="API key">
          {(attrs) => <SecretField {...attrs} {...labels} defaultValue="draft" />}
        </FieldRow>
        <SecretField aria-label="Other" {...labels} disabled />
        <Textarea aria-label="Note" density="comfortable" />
      </>,
    );
    const input = screen.getByLabelText('API key');
    expect(input).toHaveAttribute('type', 'password');
    await user.tab();
    await user.tab();
    expect(screen.getAllByRole('button', { name: 'Show' })[0]).toHaveFocus();
    await user.keyboard('[Space]');
    expect(input).toHaveAttribute('type', 'text');
    expect(input).toHaveValue('draft');
    expect(screen.getByRole('button', { name: 'Hide' })).toHaveAttribute('aria-controls', 'api');
    expect(screen.getByLabelText('Other')).toHaveAttribute('type', 'password');
    expect(screen.getByRole('button', { name: 'Show' })).toBeDisabled();
    await user.keyboard('{Enter}');
    expect(input).toHaveAttribute('type', 'password');
    expect(screen.getByLabelText('Note')).toHaveClass('min-h-24');
  });
});

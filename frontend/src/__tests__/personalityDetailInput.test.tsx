import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { DEFAULT_PERSONALITY_CONFIG } from '@/api/modules/personas';
import PersonalityDetailEditor from '@/components/PersonalityDetailEditor';

function Editor() {
  const [config, setConfig] = useState(DEFAULT_PERSONALITY_CONFIG);
  return (
    <>
      <PersonalityDetailEditor
        config={config}
        t={key => key}
        patch={change => setConfig(previous => {
          const next = structuredClone(previous);
          change(next);
          return next;
        })}
      />
      <output data-testid="draft">{JSON.stringify(config)}</output>
    </>
  );
}

it('preserves separators and word spaces while editing consecutive persona values', async () => {
  const user = userEvent.setup();
  render(<Editor />);
  await user.click(screen.getByRole('button', { name: 'personality.sections.identityCore' }));
  const field = screen.getByRole('textbox', { name: 'personality.fields.valuesLoved' });
  await user.type(field, '旧物改造{Enter}old games  ');
  expect(field).toHaveValue('旧物改造\nold games  ');
  expect(field).toHaveAccessibleDescription('personality.fieldHelp.valuesLoved');
  await user.tab();
  expect(field).toHaveValue('旧物改造\nold games');
  expect(screen.getByTestId('draft').textContent).toContain('"values_loved":["旧物改造","old games"]');
  await user.clear(field);
  expect(screen.getByTestId('draft').textContent).toContain('"values_loved":[]');
});

it('keeps line breaks inside examples and blank lines between them', async () => {
  const user = userEvent.setup();
  render(<Editor />);
  await user.click(screen.getByRole('button', { name: 'personality.sections.registers' }));
  const examples = screen.getAllByRole('textbox', { name: 'personality.fields.registerExamples' })[0];
  await user.click(examples);
  await user.paste('[User: hello]\nHi there.');
  await user.keyboard('{Enter}{Enter}');
  await user.paste('[User: bye]\nSee you.');
  await user.tab();
  expect(examples).toHaveValue('[User: hello]\nHi there.\n\n[User: bye]\nSee you.');
  expect(JSON.parse(screen.getByTestId('draft').textContent!).registers.chat.examples)
    .toEqual(['[User: hello]\nHi there.', '[User: bye]\nSee you.']);
});

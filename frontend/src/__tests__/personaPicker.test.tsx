import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { PersonaPicker } from '@/components/onboarding/persona-preview/PersonaPicker';
import { SampleSetupScope } from '@/components/onboarding/SampleSetup';
import i18n from '@/i18n';

it.each([
  ['zh-CN', 'xiaoman', '小满', 'qihao', '七号', '示例空间中的人格'],
  ['en', 'xiaoman', 'May', 'qihao', 'Seven', 'From the sample'],
])('marks only the built-in sample persona without changing selection in %s', async (
  language, defaultSlug, defaultName, sampleSlug, sampleName, hint,
) => {
  await i18n.changeLanguage(language);
  const onSelect = vi.fn();
  render(
    <PersonaPicker
      locale={language === "zh-CN" ? "zh" : "en"}
      items={[
        { slug: defaultSlug, name: defaultName, description: 'First', isCustom: false },
        { slug: sampleSlug, name: sampleName, description: 'Second', isCustom: false },
        { slug: 'custom', name: sampleName, description: 'Third', isCustom: true },
      ]}
      activeSeed={defaultSlug}
      disabled={false}
      shouldReduceMotion
      onSelect={onSelect}
      onEnter={vi.fn()}
      onCreate={vi.fn()}
    />,
  );

  expect(screen.getByText(hint)).toBeVisible();
  expect(screen.getByText('Second')).toHaveAttribute('lang', language);
  expect(screen.getByText('Second')).not.toHaveClass('line-clamp-2');
  expect(screen.getByText('Third')).not.toHaveAttribute('lang');
  const sample = screen.getByTestId(`persona-pick-${sampleSlug}`);
  expect(sample).toHaveAccessibleName(sampleName);
  expect(sample).toHaveAccessibleDescription(`Second ${hint}`);
  expect(screen.getByTestId('persona-pick-custom')).toHaveAccessibleDescription('Third');
  expect(screen.getByTestId(`persona-pick-${defaultSlug}`)).toHaveAttribute('aria-pressed', 'true');
  expect(sample).toHaveAttribute('aria-pressed', 'false');
  expect(onSelect).not.toHaveBeenCalled();
  fireEvent.click(sample);
  expect(onSelect).toHaveBeenCalledWith(sampleSlug);
});

it('offers the companion by preset key after a visit and waits for an explicit selection', async () => {
  await i18n.changeLanguage('zh-CN');
  const onSelect = vi.fn();
  const pick = (seen: boolean, disabled = false) => (
    <SampleSetupScope initialSeen={seen} key={String(seen)}>
      <PersonaPicker locale="zh" activeSeed="custom" items={[
        { slug: 'custom', name: '七号', description: 'My own', isCustom: true },
        { slug: 'qihao', name: '七号', description: 'Builtin', isCustom: false },
      ]} disabled={disabled} onSelect={onSelect} shouldReduceMotion onCreate={vi.fn()} onEnter={vi.fn()} />
    </SampleSetupScope>
  );
  const { rerender } = render(pick(true, true));
  const builtin = screen.getByTestId('persona-pick-qihao');
  expect(builtin).toHaveAccessibleDescription('Builtin 继续使用七号');
  expect(screen.getByTestId('persona-pick-custom')).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByText('继续使用七号'));
  expect(onSelect).not.toHaveBeenCalled();
  rerender(pick(true));
  fireEvent.click(screen.getByText('继续使用七号'));
  expect(onSelect).toHaveBeenCalledExactlyOnceWith('qihao');
  rerender(pick(false));
  expect(screen.queryByText('继续使用七号')).toBeNull();
});
